"""单实例：第二次启动时把已有窗口叫出来，而不是再开一份。

为什么必须有：两个进程会各自写同一个 state.json / user_tools.json，
历史记录互相覆盖不说，写盘撞在一起就是一份坏文件；
用户还会看到两个托盘图标、两枚悬浮球，以为程序出了 bug。

做法：QLockFile 抢占（进程崩了系统会释放），拿到锁的进程开一个 QLocalServer，
后来的进程连上去发一句"show"就退出，界面由前一个实例亮出来。
"""

from __future__ import annotations

import time

from PySide6.QtCore import QCoreApplication, QDir, QLockFile, QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket


def _pid_alive(pid: int) -> bool:
    """这个 pid 还在跑吗：优先用 psutil（本项目已依赖），退路直接问系统。"""
    try:
        import psutil

        return psutil.pid_exists(int(pid))
    except Exception:
        pass
    try:
        import ctypes

        process = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
        if not process:
            return False
        ctypes.windll.kernel32.CloseHandle(process)
        return True
    except Exception:
        return True  # 判断不了就当它活着，宁可不抢锁


class SingleInstance(QObject):
    """抢占实例锁；已是第二个实例时负责把消息送到第一个实例。"""

    activated = Signal()

    def __init__(self, key: str, parent: QObject | None = None):
        super().__init__(parent)
        self.key = key
        self._lock: QLockFile | None = None
        self._server: QLocalServer | None = None
        # 第二份进程是否真的把消息送到了已有实例：送不到要告诉用户，
        # 否则双击图标"什么都没发生"，只能靠任务管理器猜
        self.notified = False

    def acquire(self) -> bool:
        """返回 True 表示本进程是唯一实例；False 表示已通知旧实例，应直接退出。"""
        lock_path = QDir.temp().filePath(f"{self.key}.lock")
        lock = QLockFile(lock_path)
        # 0 = 永不把锁判为过期。这条是给"活着的实例"留的余地：
        # 时间一到就抢锁，会把正开着的第二份进程也放进来。
        # Windows 上 QLockFile 靠独占句柄判活：进程一死句柄就没了，遗留的锁文件
        # 下次 tryLock 直接接管，所以不存在"死锁卡住启动"。POSIX 上才是
        # O_EXCL + 过期时间，stale=0 会让被强杀的锁永远占着——下面的接管逻辑为它兜底。
        lock.setStaleLockTime(0)
        if lock.tryLock(200):
            self._lock = lock
            self._start_server()
            return True
        # 抢不到：先试真去叫那个实例。叫得应就是它在跑（正常路径）；
        # 叫不应再按 pid 判活——持有者已经不在了就把锁清掉自己接管，
        # 免得用户以后每次启动都只看到"已经有一份在运行"，还得去任务管理器翻。
        if self._notify_running_instance():
            self.notified = True
            return False
        if not self._take_over_dead_lock(lock):
            return False
        if lock.tryLock(200):
            self._lock = lock
            self._start_server()
            return True
        return False

    def _take_over_dead_lock(self, lock: QLockFile) -> bool:
        """锁的主人已经不在就删掉锁；还活着就什么都不做（可能是卡在模态框）。"""
        try:
            # 顺序是 (pid, appname, hostname)——Qt 的文档没写清，写反了会把 appname
            # 当成主机名，于是每次都被判成"别的机器留下的锁"，永远不接管
            pid, _app, host = lock.getLockInfo()
        except Exception:
            return False
        import socket

        if host and host != socket.gethostname():
            # 别的机器留下的锁：判断不了死活，不动它
            return False
        if pid and _pid_alive(pid):
            return False
        try:
            return bool(lock.removeStaleLockFile())
        except Exception:
            return False

    def release(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server = None
        if self._lock is not None:
            self._lock.unlock()
            self._lock = None

    # ---------- 内部 ----------

    def _start_server(self) -> None:
        # 上次异常退出可能留下同名 socket 文件，先清掉再 listen
        QLocalServer.removeServer(self.key)
        server = QLocalServer(self)
        server.setSocketOptions(QLocalServer.UserAccessOption)
        server.newConnection.connect(self._on_connection)
        server.listen(self.key)
        self._server = server

    def _on_connection(self) -> None:
        if self._server is None:
            return
        while self._server.hasPendingConnections():
            socket = self._server.nextPendingConnection()
            if socket is None:
                continue
            socket.readyRead.connect(lambda s=socket: self._read_and_close(s))
            socket.disconnected.connect(socket.deleteLater)
            # 数据可能在信号连上之前就到了，这里补读一次
            if socket.bytesAvailable():
                self._read_and_close(socket)

    def _read_and_close(self, socket: QLocalSocket) -> None:
        message = bytes(socket.readAll()).decode("utf-8", "ignore").strip()
        try:
            socket.disconnectFromServer()
        except RuntimeError:
            pass
        if message == "show":
            self.activated.emit()

    def _notify_running_instance(self) -> bool:
        """给已有实例发 "show"；连不上时重试几次（旧实例可能刚在起服务）。

        返回是否送达。连不上不重试的话，用户会看到"双击没反应"——
        而真正的原因可能是旧实例卡在某个模态框里。
        """
        for attempt in range(3):
            socket = QLocalSocket()
            socket.connectToServer(self.key)
            if socket.waitForConnected(600):
                break
            socket.abort()
            if attempt < 2:
                time.sleep(0.25)
        else:
            return False
        socket.write(b"show")
        socket.flush()
        # 必须让 Qt 真正把字节推出去再断开：断得太早，服务端只会收到一个空连接。
        # 这里手动抽几轮事件，而不是干等 bytesToWrite 归零——不跑事件循环它不会变。
        app = QCoreApplication.instance()
        deadline = time.monotonic() + 0.3
        while time.monotonic() < deadline and socket.bytesToWrite() > 0:
            if app is not None:
                app.processEvents()
            else:
                socket.waitForBytesWritten(30)
        socket.disconnectFromServer()
        return True
