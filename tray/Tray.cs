// The tray icon. It starts the viewer, opens it in the browser, and stops it again.
//
// It holds no monitor logic and ends no process. The viewer closes by itself when its input closes,
// so it can finish a stop that is under way, and it also closes when this program is gone.
//
// Built by scripts/build-tray.ps1 with the C# compiler that is part of Windows, which knows C# 5 only.
// That script adds the class Config, with the version and the paths to Python and to this repository.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

static class Program
{
    [DllImport("user32.dll")]
    static extern bool SetProcessDPIAware();

    [STAThread]
    static void Main(string[] args)
    {
        bool quiet = Array.IndexOf(args, "--quiet") >= 0;
        bool first;
        using (var show = new EventWaitHandle(false, EventResetMode.AutoReset, @"Local\AgentResourceMonitor.Tray", out first))
        {
            if (!first)  // it is in the tray already, so let that one open the viewer
            {
                if (!quiet) show.Set();
                return;
            }
            SetProcessDPIAware();
            Application.EnableVisualStyles();
            SynchronizationContext.SetSynchronizationContext(new WindowsFormsSynchronizationContext());
            using (var tray = new Tray())
            {
                var ui = SynchronizationContext.Current;
                ThreadPool.RegisterWaitForSingleObject(
                    show, delegate { ui.Post(delegate { tray.Open(); }, null); }, null, Timeout.Infinite, false);
                if (!quiet) tray.Open();
                Application.Run();
            }
        }
    }
}

class Tray : IDisposable
{
    const string Name = "Agent Resource Monitor";

    readonly SynchronizationContext ui = SynchronizationContext.Current;
    readonly NotifyIcon icon = new NotifyIcon();
    readonly ToolStripMenuItem open, toggle;
    readonly Icon on, off;

    Process viewer;      // null when it does not run
    string url;          // null until the viewer has said where it is
    string browser;      // the program chosen for the page, null for the default browser
    bool openWhenReady, stopping, openAfterStop;
    readonly List<string> errors = new List<string>();

    public Tray()
    {
        using (var file = typeof(Tray).Assembly.GetManifestResourceStream("tray.ico"))
            on = new Icon(file, SystemInformation.SmallIconSize);
        off = Gray(on);
        open = new ToolStripMenuItem("Open viewer", null, delegate { Open(); });
        open.Font = new Font(open.Font, FontStyle.Bold);
        toggle = new ToolStripMenuItem("", null, delegate { if (viewer == null) Start(); else Stop(); });
        var menu = new ContextMenuStrip();
        menu.Items.Add(open);
        foreach (var name in new[] { "Microsoft Edge", "Microsoft Edge Beta", "Google Chrome", "Mozilla Firefox" })
        {
            string path = Find(name);
            if (path != null) menu.Items.Add("Open in " + name.Substring(name.IndexOf(' ') + 1), null, delegate { Open(path); });
        }
        menu.Items.AddRange(new ToolStripItem[] { new ToolStripSeparator(), toggle,
            new ToolStripMenuItem("Exit", null, delegate { Application.Exit(); }) });
        icon.ContextMenuStrip = menu;
        icon.MouseClick += delegate(object s, MouseEventArgs e) { if (e.Button == MouseButtons.Left) Open(); };
        Show();
        icon.Visible = true;
    }

    /// <summary>Open the page, and start the viewer first if needed. Without a path it opens in the default browser.</summary>
    public void Open(string path = null)
    {
        browser = path;  // kept, because the page may open only after the viewer has started
        if (stopping) openAfterStop = true;
        else if (url != null) Browse();
        else
        {
            openWhenReady = true;
            if (viewer == null) Start();
        }
    }

    void Start()
    {
        errors.Clear();
        var info = new ProcessStartInfo(Config.Python, "-u -m agent_resource_monitor screen --no-browser --until-input-closes")
        {
            WorkingDirectory = Config.Folder, UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
        };
        var started = new Process { StartInfo = info, EnableRaisingEvents = true };
        started.OutputDataReceived += delegate(object s, DataReceivedEventArgs e) { ui.Post(delegate { Said(started, e.Data); }, null); };
        started.ErrorDataReceived += delegate(object s, DataReceivedEventArgs e)
        {
            ui.Post(delegate { if (started == viewer && !string.IsNullOrWhiteSpace(e.Data)) errors.Add(e.Data.Trim()); }, null);
        };
        started.Exited += delegate
        {
            started.WaitForExit();  // until everything it wrote has been read
            ui.Post(delegate { Ended(started); }, null);
        };
        viewer = started;
        try
        {
            started.Start();
        }
        catch (Exception e)
        {
            viewer = null;
            openWhenReady = false;
            Show();
            Complain(e.Message + "\n\nPython: " + Config.Python + "\nFolder: " + Config.Folder
                + "\n\nIf either has moved, run scripts\\build-tray.ps1 again.");
            return;
        }
        started.BeginOutputReadLine();
        started.BeginErrorReadLine();
        Show();
    }

    void Said(Process who, string line)
    {
        const string before = "The screen is at ";
        if (who != viewer || line == null || !line.StartsWith(before + "http://127.0.0.1:")) return;
        url = line.Substring(before.Length).Trim();
        Show();
        if (openWhenReady && !stopping) Browse();
        openWhenReady = false;
    }

    void Stop()
    {
        stopping = true;
        url = null;
        openWhenReady = false;
        Show();
        viewer.StandardInput.Close();
    }

    void Ended(Process who)
    {
        if (who != viewer) return;
        bool failed = who.ExitCode != 0 && !stopping;
        bool again = openAfterStop;
        viewer = null;
        url = null;
        stopping = openWhenReady = openAfterStop = false;
        who.Dispose();
        Show();
        if (failed) Complain("The viewer closed with an error." + (errors.Count > 0 ? "\n\n" + errors[errors.Count - 1] : ""));
        else if (again) Open(browser);
    }

    void Show()
    {
        bool running = url != null;
        toggle.Text = viewer == null ? "Start viewer" : "Stop viewer";
        toggle.Enabled = !stopping;
        icon.Icon = running ? on : off;
        icon.Text = Name + " " + Config.Version + (running ? " - viewer running" : stopping ? " - viewer stopping" : viewer != null ? " - viewer starting" : " - viewer stopped");
    }

    /// <summary>Where a browser is, from the list that Windows keeps for its default apps, or null.</summary>
    static string Find(string name)
    {
        // The list has a name for each. The file name would not do, because Edge and Edge Beta are both msedge.exe.
        foreach (var hive in new[] { Registry.CurrentUser, Registry.LocalMachine })
            using (var list = hive.OpenSubKey(@"SOFTWARE\Clients\StartMenuInternet"))
                foreach (var key in list == null ? new string[0] : list.GetSubKeyNames())
                {
                    string entry = list.Name + "\\" + key;
                    if (Registry.GetValue(entry, "", null) as string != name) continue;
                    var path = (Registry.GetValue(entry + @"\shell\open\command", "", null) as string ?? "").Trim('"');
                    if (File.Exists(path)) return path;
                }
        return null;
    }

    void Browse()
    {
        try
        {
            var info = browser == null ? new ProcessStartInfo(url) : new ProcessStartInfo(browser, '"' + url + '"');
            info.UseShellExecute = true;
            Process.Start(info);
        }
        catch (Exception e)
        {
            Complain("The browser could not be opened. " + e.Message);
        }
    }

    static void Complain(string text)
    {
        MessageBox.Show(text, Name, MessageBoxButtons.OK, MessageBoxIcon.Warning);
    }

    [DllImport("user32.dll")]
    static extern bool DestroyIcon(IntPtr handle);

    static Icon Gray(Icon source)
    {
        using (var picture = source.ToBitmap())
        {
            for (int x = 0; x < picture.Width; x++)
                for (int y = 0; y < picture.Height; y++)
                {
                    var c = picture.GetPixel(x, y);
                    int g = 110 + (c.R * 30 + c.G * 59 + c.B * 11) / 400;  // seen on a light and on a dark taskbar
                    picture.SetPixel(x, y, Color.FromArgb(c.A, g, g, g));
                }
            var handle = picture.GetHicon();
            try { using (var borrowed = Icon.FromHandle(handle)) return (Icon)borrowed.Clone(); }
            finally { DestroyIcon(handle); }
        }
    }

    public void Dispose()
    {
        icon.Visible = false;
        icon.Dispose();
        if (viewer != null && !stopping) viewer.StandardInput.Close();  // it ends by itself, also after this program
    }
}
