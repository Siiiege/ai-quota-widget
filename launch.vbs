Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = dir
pythonw = dir & "\.venv\Scripts\pythonw.exe"
script = dir & "\app.py"
shell.Run """" & pythonw & """ """ & script & """", 0, False
