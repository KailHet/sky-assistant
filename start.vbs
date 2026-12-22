' Sky — запуск без консольного окна (двойной клик по этому файлу).
Option Explicit
Dim sh, fso, dir, rc
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = dir

' Если зависимости ещё не установлены — запускаем start.bat (он поставит их и покажет прогресс).
rc = sh.Run("cmd /c python -c ""import PIL"" >nul 2>nul", 0, True)
If rc <> 0 Then
  sh.Run """" & dir & "\start.bat""", 1, False
  WScript.Quit 0
End If

' pythonw не найден в PATH — пусть start.bat разберётся (и покажет ошибку, если что).
rc = sh.Run("cmd /c where pythonw >nul 2>nul", 0, True)
If rc <> 0 Then
  sh.Run """" & dir & "\start.bat""", 1, False
  WScript.Quit 0
End If

sh.Run "pythonw.exe """ & dir & "\sky.py""", 0, False
