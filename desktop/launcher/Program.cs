using System;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Threading;

internal static class Program
{
    private const string AppUrl = "http://localhost:3001/ollama-chat/";
    private const string HealthUrl = "http://127.0.0.1:3001/api/health";
    private const string OllamaUrl = "http://127.0.0.1:11434/api/tags";

    private static bool UrlOk(string url, int timeoutMs)
    {
        try
        {
            HttpWebRequest req = (HttpWebRequest)WebRequest.Create(url);
            req.Timeout = timeoutMs;
            req.ReadWriteTimeout = timeoutMs;
            req.Method = "GET";
            using (HttpWebResponse resp = (HttpWebResponse)req.GetResponse())
            {
                int code = (int)resp.StatusCode;
                return code >= 200 && code < 300;
            }
        }
        catch
        {
            return false;
        }
    }

    private static void StartHidden(string fileName, string arguments, string workingDir)
    {
        ProcessStartInfo psi = new ProcessStartInfo();
        psi.FileName = fileName;
        psi.Arguments = arguments;
        if (!string.IsNullOrEmpty(workingDir)) psi.WorkingDirectory = workingDir;
        psi.WindowStyle = ProcessWindowStyle.Hidden;
        psi.CreateNoWindow = true;
        psi.UseShellExecute = false;
        try { Process.Start(psi); } catch { }
    }

    private static string FindServerScript(string exeDir)
    {
        string envDir = Environment.GetEnvironmentVariable("LOCAL_WORKSPACE_DIR");
        string[] candidates = new string[]
        {
            string.IsNullOrEmpty(envDir) ? null : Path.Combine(envDir, "ollama-chat", "server.py"),
            Path.Combine(exeDir, "ollama-chat", "server.py"),
            Path.Combine(exeDir, "server.py"),
            @"C:\Users\boser\OneDrive\Documents\Default Project\ollama-chat\server.py"
        };
        foreach (string c in candidates)
        {
            if (!string.IsNullOrEmpty(c) && File.Exists(c)) return c;
        }
        return null;
    }

    private static void Main()
    {
        string exeDir = AppDomain.CurrentDomain.BaseDirectory;

        if (!UrlOk(OllamaUrl, 1500))
        {
            StartHidden("cmd.exe", "/c set OLLAMA_NUM_PARALLEL=1 && set OLLAMA_MAX_LOADED_MODELS=1 && set OLLAMA_KEEP_ALIVE=5m && set LLAMA_ARG_CACHE_RAM=1024 && set OLLAMA_CACHE_RAM=1024 && ollama serve", null);
            for (int i = 0; i < 24 && !UrlOk(OllamaUrl, 1000); i++) Thread.Sleep(500);
        }

        if (!UrlOk(HealthUrl, 1500))
        {
            string script = FindServerScript(exeDir);
            if (script != null)
            {
                string root = Path.GetDirectoryName(Path.GetDirectoryName(script));
                StartHidden("python", "\"" + script + "\" 3001 --auto-shutdown", root);
                for (int i = 0; i < 40 && !UrlOk(HealthUrl, 1000); i++) Thread.Sleep(500);
            }
        }

        string brave = @"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe";
        string edge1 = @"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe";
        string edge2 = @"C:\Program Files\Microsoft\Edge\Application\msedge.exe";
        try
        {
            if (File.Exists(brave)) Process.Start(brave, "--app=" + AppUrl + " --window-size=1320,860");
            else if (File.Exists(edge1)) Process.Start(edge1, "--app=" + AppUrl + " --window-size=1320,860");
            else if (File.Exists(edge2)) Process.Start(edge2, "--app=" + AppUrl + " --window-size=1320,860");
            else Process.Start(AppUrl);
        }
        catch
        {
            try { Process.Start(AppUrl); } catch { }
        }
    }
}
