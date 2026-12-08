' Beauty Workbench - silent launcher (no console window)
' Pure ASCII on purpose: Windows Script Host may read this file as ANSI/GBK,
' so any non-ASCII char (e.g. a Chinese file name) would break the path.
' Preferred path: runtime\pythonw.exe run.py (no console, no VBScript needed at runtime).
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
pyw = scriptDir & "\runtime\pythonw.exe"
runpy = scriptDir & "\run.py"
If fso.FileExists(pyw) And fso.FileExists(runpy) Then
  shell.CurrentDirectory = scriptDir
  shell.Run """" & pyw & """ """ & runpy & """", 0, False
Else
  shell.Run """" & scriptDir & "\start.bat""", 0, False
End If
