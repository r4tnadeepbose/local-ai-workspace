Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

workspace = "C:\Users\boser\OneDrive\Documents\Default Project"
brave = "C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe"
url = "http://localhost:3001/ollama-chat/"

Function PortListening(port)
  On Error Resume Next
  Set exec = WshShell.Exec("cmd /c netstat -ano | findstr /R /C:"":" & port & " .*LISTENING""")
  out = exec.StdOut.ReadAll()
  PortListening = (Len(Trim(out)) > 0)
  On Error Goto 0
End Function

If Not PortListening("11434") Then
  WshShell.Run "cmd /c set OLLAMA_NUM_PARALLEL=1 && set OLLAMA_MAX_LOADED_MODELS=1 && set OLLAMA_KEEP_ALIVE=3m && set LLAMA_ARG_CACHE_RAM=1024 && set OLLAMA_CACHE_RAM=1024 && ollama serve", 0, False
  WScript.Sleep 3000
End If

If Not PortListening("3001") Then
  WshShell.Run "cmd /c cd /d """ & workspace & """ && python """ & workspace & "\ollama-chat\server.py"" 3001 --auto-shutdown", 0, False
  WScript.Sleep 2000
End If

If fso.FileExists(brave) Then
  WshShell.Run """" & brave & """ """ & url & """", 1, False
Else
  WshShell.Run """" & url & """", 1, False
End If
