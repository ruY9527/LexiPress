' LexiPress Desktop launcher - no console window (pythonw.exe). Keep this file pure ASCII.
Option Explicit
Dim shell, fso, here, py, args, i
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
here = Left(WScript.ScriptFullName, InStrRev(WScript.ScriptFullName, "\"))
py = "D:\software_env\anaconda3\pythonw.exe"
If Not fso.FileExists(py) Then py = "pythonw.exe"
shell.CurrentDirectory = here
args = ""
For i = 0 To WScript.Arguments.Count - 1
  args = args & " """ & WScript.Arguments(i) & """"
Next
shell.Run """" & py & """ """ & here & "main.py"" --desktop" & args, 0, False
