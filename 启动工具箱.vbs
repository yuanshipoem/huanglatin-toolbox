' Huanglatin Toolbox launcher - ASCII only to avoid WSH encoding errors
' Starts pythonw.exe with no console, detached from any task tree.
Option Explicit

Dim fso, shell, here, pyw, mainPy, cmd

Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

here = fso.GetParentFolderName(WScript.ScriptFullName)
pyw = here & "\.venv\Scripts\pythonw.exe"
mainPy = here & "\main.py"

If Not fso.FileExists(pyw) Then
    pyw = fso.GetParentFolderName(here) & "\.venv\Scripts\pythonw.exe"
End If
If Not fso.FileExists(pyw) Then
    pyw = "pythonw.exe"
End If

If Not fso.FileExists(mainPy) Then
    MsgBox "main.py not found. Keep this launcher next to main.py.", 16, "Launch failed"
    WScript.Quit 1
End If

cmd = """" & pyw & """ """ & mainPy & """"
shell.CurrentDirectory = here
shell.Run cmd, 0, False
