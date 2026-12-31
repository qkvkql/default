using Microsoft.Win32;
using System.Collections.ObjectModel;
using System.Collections.Specialized;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;

namespace PythonManager;

public class ProjectModel : INotifyPropertyChanged
{
    private static readonly Brush StoppedBrush = Brushes.Crimson;
    private static readonly Brush ReadyBrush = CreateFrozenBrush(158, 158, 158);
    private static readonly Brush RunningBrush = Brushes.LimeGreen;
    private static readonly Brush CompletedBrush = CreateFrozenBrush(78, 201, 176);
    private static readonly Brush FailedBrush = Brushes.OrangeRed;

    public string Name { get; set; } = string.Empty;
    public string FolderPath { get; set; } = string.Empty;
    public string Command { get; set; } = string.Empty;
    public int? Port { get; set; }
    public bool IsOneTime { get; set; }
    public string? BrowserUrl { get; set; }
    public bool PreferFirefox { get; set; }

    internal string OrderKey => $"{Name}|{FolderPath}|{Command}";

    public string ModeBadge => IsOneTime
        ? "One-time"
        : (Port.HasValue ? $"Port {Port.Value}" : "Server");

    public string PortDisplay => IsOneTime
        ? "N/A (One-time script)"
        : (Port.HasValue ? Port.Value.ToString() : "N/A");

    public bool HasBrowserUrl => !string.IsNullOrWhiteSpace(BrowserUrl);

    public string BrowserDisplay => string.IsNullOrWhiteSpace(BrowserUrl)
        ? string.Empty
        : (PreferFirefox ? $"{BrowserUrl} (Firefox)" : BrowserUrl);

    private string _status = "Stopped";
    public string Status
    {
        get => _status;
        set
        {
            _status = value;
            OnPropertyChanged(nameof(Status));
        }
    }

    private Brush _statusColor = StoppedBrush;
    public Brush StatusColor
    {
        get => _statusColor;
        set
        {
            _statusColor = value;
            OnPropertyChanged(nameof(StatusColor));
        }
    }

    private bool _isRunning;
    public bool IsRunning
    {
        get => _isRunning;
        set
        {
            _isRunning = value;
            OnPropertyChanged(nameof(IsRunning));
            OnPropertyChanged(nameof(CanStart));
        }
    }

    public bool CanStart => !IsRunning;

    private bool _canMoveUp;
    public bool CanMoveUp
    {
        get => _canMoveUp;
        set
        {
            if (_canMoveUp != value)
            {
                _canMoveUp = value;
                OnPropertyChanged(nameof(CanMoveUp));
            }
        }
    }

    private bool _canMoveDown;
    public bool CanMoveDown
    {
        get => _canMoveDown;
        set
        {
            if (_canMoveDown != value)
            {
                _canMoveDown = value;
                OnPropertyChanged(nameof(CanMoveDown));
            }
        }
    }

    private bool _isDropTarget;
    public bool IsDropTarget
    {
        get => _isDropTarget;
        set
        {
            if (_isDropTarget != value)
            {
                _isDropTarget = value;
                OnPropertyChanged(nameof(IsDropTarget));
            }
        }
    }

    private string _lastOutput = string.Empty;
    public string LastOutput
    {
        get => _lastOutput;
        set
        {
            _lastOutput = value;
            OnPropertyChanged(nameof(LastOutput));
            OnPropertyChanged(nameof(HasLastOutput));
        }
    }

    public bool HasLastOutput => !string.IsNullOrWhiteSpace(LastOutput);

    public IntPtr JobHandle { get; set; } = IntPtr.Zero;
    public Process? Process { get; set; }
    internal int RunGeneration { get; set; }

    public void InitializeIdleState()
    {
        if (IsOneTime)
        {
            Status = "Ready";
            StatusColor = ReadyBrush;
        }
        else
        {
            Status = "Stopped";
            StatusColor = StoppedBrush;
        }
    }

    public void SetRunningState()
    {
        Status = "Running";
        StatusColor = RunningBrush;
        IsRunning = true;
    }

    public void SetStoppedState()
    {
        Status = "Stopped";
        StatusColor = StoppedBrush;
        IsRunning = false;
    }

    public void SetExitedState(int exitCode)
    {
        IsRunning = false;
        if (exitCode == 0)
        {
            Status = IsOneTime ? "Completed" : "Stopped";
            StatusColor = IsOneTime ? CompletedBrush : StoppedBrush;
        }
        else
        {
            Status = $"Failed ({exitCode})";
            StatusColor = FailedBrush;
        }
    }

    public event PropertyChangedEventHandler? PropertyChanged;

    protected void OnPropertyChanged(string name)
    {
        PropertyChanged?.Invoke(this, new PropertyChangedEventArgs(name));
    }

    private static Brush CreateFrozenBrush(byte r, byte g, byte b)
    {
        var brush = new SolidColorBrush(Color.FromRgb(r, g, b));
        brush.Freeze();
        return brush;
    }
}

public partial class MainWindow : Window
{
    private const uint JobObjectLimitKillOnJobClose = 0x2000;
    private const int MaxOutputLines = 25;

    private static readonly JsonSerializerOptions OrderJsonOptions = new()
    {
        WriteIndented = true
    };

    private readonly string? _orderFilePathOverride;
    private bool _isClosing;
    private bool _suppressOrderSave;
    private Point _dragStartPoint;
    private ProjectModel? _draggedProject;

    public ObservableCollection<ProjectModel> Projects { get; set; }

    public MainWindow() : this(null)
    {
    }

    public MainWindow(string? orderFilePathOverride)
    {
        _orderFilePathOverride = orderFilePathOverride;
        InitializeComponent();

        var defaultProjects = CreateDefaultProjects();
        foreach (var project in defaultProjects)
        {
            project.InitializeIdleState();
        }

        Projects = new ObservableCollection<ProjectModel>(ApplySavedOrder(defaultProjects));
        Projects.CollectionChanged += Projects_CollectionChanged;
        UpdateMoveCapabilities();

        ProjectList.ItemsSource = Projects;
    }

    private static List<ProjectModel> CreateDefaultProjects()
    {
        return new List<ProjectModel>
        {
            new()
            {
                Name = "Scraping WMO & Show Table",
                FolderPath = @"D:\文档\Python\Weather Stations Scraper",
                Command = "python app.py",
                Port = 1000
            },
            new()
            {
                Name = "One Station Card",
                FolderPath = @"D:\文档\Python\Weather Stations Scraper",
                Command = "python -m http.server 1001",
                Port = 1001
            },
            new()
            {
                Name = "GHCND Statistics",
                FolderPath = @"D:\文档\Python\获取GHCND站点统计",
                Command = "python app.py",
                Port = 1002
            },
            new()
            {
                Name = "View Table in Browser",
                FolderPath = @"D:\文档\Python\浏览器看表",
                Command = "python app.py",
                Port = 1003
            },
            new()
            {
                Name = "Q-Weather均温",
                FolderPath = @"D:\文档\Python\计算八点法日均温(q-weather版)",
                Command = "python app.py",
                Port = 1004
            },
            new()
            {
                Name = "Generate Stations",
                FolderPath = @"D:\文档\Python\气象站效率工具",
                Command = "python generate_stations.py",
                Port = null,
                IsOneTime = true
            },
            new()
            {
                Name = "WIGOS Search Server",
                FolderPath = @"D:\文档\Python\气象站效率工具",
                Command = "python wigos_server.py",
                Port = 1005
            },
            new()
            {
                Name = "Temp Records to Google Sheets",
                FolderPath = @"D:\文档\Python\Update Daily Temperature Records to Google Spreadsheets",
                Command = @".venv\Scripts\python.exe app.py",
                Port = 5000,
                BrowserUrl = "http://127.0.0.1:5000/"
            },
            new()
            {
                Name = "Station Sheet Editor",
                FolderPath = @"D:\文档\Python\Modify Stations Sheet File out of Excel Software",
                Command = "python station_editor.py",
                Port = 5003
            },
            new()
            {
                Name = "Pogodaiklimat Scraper",
                FolderPath = @"D:\文档\Python\Get daily min&max&avg from pogodaiklimat summary",
                Command = "py web_console.py",
                Port = 5002
            },
            new()
            {
                Name = "Color-coded Isotherm Map",
                FolderPath = @"D:\文档\Python\color-coded isotherm map",
                Command = "python app.py",
                Port = 5001,
                BrowserUrl = "http://127.0.0.1:5001",
                PreferFirefox = true
            },
            new()
            {
                Name = "NASA VIIRS Nighttime IR BT",
                FolderPath = @"D:\文档\Python\查询NASA卫星夜间红外亮温",
                Command = "python app.py",
                Port = 5004,
                BrowserUrl = "http://127.0.0.1:5004/"
            }
        };
    }

    private sealed class SavedOrderEntry
    {
        public string Key { get; set; } = string.Empty;
        public string Name { get; set; } = string.Empty;
    }

    private IEnumerable<string> GetOrderCandidatePaths()
    {
        if (!string.IsNullOrWhiteSpace(_orderFilePathOverride))
        {
            yield return _orderFilePathOverride;
            yield break;
        }

        string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        if (!string.IsNullOrWhiteSpace(localAppData))
        {
            yield return Path.Combine(localAppData, "PythonCommandCenter", "project_order.json");
        }

        yield return Path.Combine(AppContext.BaseDirectory, "project_order.json");
    }

    private List<ProjectModel> ApplySavedOrder(List<ProjectModel> defaults)
    {
        List<SavedOrderEntry>? savedEntries = null;
        foreach (string path in GetOrderCandidatePaths())
        {
            try
            {
                if (!File.Exists(path))
                {
                    continue;
                }

                string json = File.ReadAllText(path, Encoding.UTF8);
                savedEntries = JsonSerializer.Deserialize<List<SavedOrderEntry>>(json, OrderJsonOptions);
                if (savedEntries is not null && savedEntries.Count > 0)
                {
                    break;
                }
            }
            catch
            {
                // Ignore corrupted or inaccessible order file and try fallback
            }
        }

        if (savedEntries is null || savedEntries.Count == 0)
        {
            return defaults;
        }

        var remaining = new List<ProjectModel>(defaults);
        var ordered = new List<ProjectModel>(defaults.Count);

        foreach (var entry in savedEntries)
        {
            int idx = -1;
            if (!string.IsNullOrEmpty(entry.Key))
            {
                idx = remaining.FindIndex(p => string.Equals(p.OrderKey, entry.Key, StringComparison.Ordinal));
            }
            if (idx < 0 && !string.IsNullOrEmpty(entry.Name))
            {
                idx = remaining.FindIndex(p => string.Equals(p.Name, entry.Name, StringComparison.Ordinal));
            }

            if (idx >= 0)
            {
                ordered.Add(remaining[idx]);
                remaining.RemoveAt(idx);
            }
        }

        // Append any newly added projects that weren't in the saved order file yet
        ordered.AddRange(remaining);
        return ordered;
    }

    private void SaveProjectOrder()
    {
        if (_suppressOrderSave)
        {
            return;
        }

        var entries = Projects
            .Select(p => new SavedOrderEntry { Key = p.OrderKey, Name = p.Name })
            .ToList();
        string json = JsonSerializer.Serialize(entries, OrderJsonOptions);

        foreach (string path in GetOrderCandidatePaths())
        {
            try
            {
                string? dir = Path.GetDirectoryName(path);
                if (!string.IsNullOrEmpty(dir))
                {
                    Directory.CreateDirectory(dir);
                }
                File.WriteAllText(path, json, Encoding.UTF8);
                return;
            }
            catch
            {
                // Try fallback path if primary location is not writable
            }
        }
    }

    private void Projects_CollectionChanged(object? sender, NotifyCollectionChangedEventArgs e)
    {
        UpdateMoveCapabilities();
        SaveProjectOrder();
    }

    private void UpdateMoveCapabilities()
    {
        for (int i = 0; i < Projects.Count; i++)
        {
            Projects[i].CanMoveUp = i > 0;
            Projects[i].CanMoveDown = i < Projects.Count - 1;
        }
    }

    private void MoveProject(ProjectModel project, int delta)
    {
        int oldIndex = Projects.IndexOf(project);
        int newIndex = oldIndex + delta;
        if (oldIndex < 0 || newIndex < 0 || newIndex >= Projects.Count || oldIndex == newIndex)
        {
            return;
        }

        Projects.Move(oldIndex, newIndex);
    }

    private void BtnMoveUp_Click(object sender, RoutedEventArgs e)
    {
        if (sender is Button { DataContext: ProjectModel project })
        {
            MoveProject(project, -1);
        }
    }

    private void BtnMoveDown_Click(object sender, RoutedEventArgs e)
    {
        if (sender is Button { DataContext: ProjectModel project })
        {
            MoveProject(project, 1);
        }
    }

    private void Row_MouseLeftButtonDown(object sender, MouseButtonEventArgs e)
    {
        if (sender is Border { DataContext: ProjectModel project })
        {
            _dragStartPoint = e.GetPosition(this);
            _draggedProject = project;
        }
    }

    private void Row_MouseLeftButtonUp(object sender, MouseButtonEventArgs e)
    {
        _draggedProject = null;
    }

    private void Row_MouseMove(object sender, MouseEventArgs e)
    {
        if (e.LeftButton != MouseButtonState.Pressed || _draggedProject is null || sender is not Border border)
        {
            return;
        }

        Point currentPos = e.GetPosition(this);
        Vector diff = _dragStartPoint - currentPos;
        if (Math.Abs(diff.X) < SystemParameters.MinimumHorizontalDragDistance &&
            Math.Abs(diff.Y) < SystemParameters.MinimumVerticalDragDistance)
        {
            return;
        }

        var source = _draggedProject;
        _draggedProject = null;
        try
        {
            DragDrop.DoDragDrop(border, source, DragDropEffects.Move);
        }
        finally
        {
            ClearAllDropTargets();
        }
    }

    private void Row_DragOver(object sender, DragEventArgs e)
    {
        if (!e.Data.GetDataPresent(typeof(ProjectModel)))
        {
            e.Effects = DragDropEffects.None;
            e.Handled = true;
            return;
        }

        e.Effects = DragDropEffects.Move;
        e.Handled = true;

        var source = e.Data.GetData(typeof(ProjectModel)) as ProjectModel;
        if (sender is Border { DataContext: ProjectModel target } && !ReferenceEquals(source, target))
        {
            target.IsDropTarget = true;
        }

        // Auto-scroll when dragging near the top or bottom edge of the scroll viewport
        Point scrollPos = e.GetPosition(ProjectScrollViewer);
        const double scrollZone = 32;
        if (scrollPos.Y < scrollZone)
        {
            ProjectScrollViewer.ScrollToVerticalOffset(Math.Max(0, ProjectScrollViewer.VerticalOffset - 12));
        }
        else if (scrollPos.Y > ProjectScrollViewer.ActualHeight - scrollZone)
        {
            ProjectScrollViewer.ScrollToVerticalOffset(ProjectScrollViewer.VerticalOffset + 12);
        }
    }

    private void Row_DragLeave(object sender, DragEventArgs e)
    {
        if (sender is Border { DataContext: ProjectModel target })
        {
            target.IsDropTarget = false;
        }
    }

    private void Row_Drop(object sender, DragEventArgs e)
    {
        ClearAllDropTargets();

        if (!e.Data.GetDataPresent(typeof(ProjectModel)) || sender is not Border { DataContext: ProjectModel target })
        {
            return;
        }

        var source = e.Data.GetData(typeof(ProjectModel)) as ProjectModel;
        if (source is null || ReferenceEquals(source, target))
        {
            return;
        }

        int oldIndex = Projects.IndexOf(source);
        int newIndex = Projects.IndexOf(target);
        if (oldIndex >= 0 && newIndex >= 0 && oldIndex != newIndex)
        {
            Projects.Move(oldIndex, newIndex);
        }
        e.Handled = true;
    }

    private void ClearAllDropTargets()
    {
        foreach (var project in Projects)
        {
            project.IsDropTarget = false;
        }
    }

    private void BtnStart_Click(object sender, RoutedEventArgs e)
    {
        if (sender is Button { DataContext: ProjectModel project })
        {
            StartProject(project);
        }
    }

    private void BtnStop_Click(object sender, RoutedEventArgs e)
    {
        if (sender is Button { DataContext: ProjectModel project })
        {
            StopProject(project);
        }
    }

    private void StartProject(ProjectModel p)
    {
        if (p.IsRunning)
        {
            return;
        }

        if (!Directory.Exists(p.FolderPath))
        {
            MessageBox.Show($"Project folder does not exist:\n{p.FolderPath}", "Folder Not Found", MessageBoxButton.OK, MessageBoxImage.Error);
            return;
        }

        Uri? browserUri = null;
        if (!string.IsNullOrWhiteSpace(p.BrowserUrl))
        {
            if (!Uri.TryCreate(p.BrowserUrl, UriKind.Absolute, out browserUri)
                || !browserUri.IsLoopback
                || (browserUri.Scheme != Uri.UriSchemeHttp && browserUri.Scheme != Uri.UriSchemeHttps)
                || (p.Port.HasValue && p.Port.Value != browserUri.Port))
            {
                MessageBox.Show($"The browser URL or port for {p.Name} is invalid.", "Invalid Project Configuration", MessageBoxButton.OK, MessageBoxImage.Error);
                return;
            }

            if (!ProjectStartup.IsPortAvailable(browserUri, out string? error))
            {
                MessageBox.Show(
                    $"Cannot start {p.Name} because port {browserUri.Port} is in use or unavailable.\n\nStop the other server using this port, then try again.\n\n{error}",
                    "Port Unavailable", MessageBoxButton.OK, MessageBoxImage.Warning);
                return;
            }
        }

        IntPtr jobHandle = IntPtr.Zero;
        Process? process = null;

        try
        {
            jobHandle = CreateJobObject(IntPtr.Zero, null);
            var info = new JOBOBJECT_BASIC_LIMIT_INFORMATION
            {
                LimitFlags = JobObjectLimitKillOnJobClose
            };
            var extendedInfo = new JOBOBJECT_EXTENDED_LIMIT_INFORMATION
            {
                BasicLimitInformation = info
            };

            int length = Marshal.SizeOf(typeof(JOBOBJECT_EXTENDED_LIMIT_INFORMATION));
            IntPtr extendedInfoPtr = Marshal.AllocHGlobal(length);
            try
            {
                Marshal.StructureToPtr(extendedInfo, extendedInfoPtr, false);
                SetInformationJobObject(jobHandle, JobObjectInfoType.ExtendedLimitInformation, extendedInfoPtr, (uint)length);
            }
            finally
            {
                Marshal.FreeHGlobal(extendedInfoPtr);
            }

            var outputLines = new Queue<string>();
            var outputLock = new object();
            var browserReady = browserUri is null
                ? null
                : new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
            int runGen = ++p.RunGeneration;

            void AppendOutput(string? line)
            {
                if (string.IsNullOrWhiteSpace(line))
                {
                    return;
                }

                if (browserUri is not null && ProjectStartup.IsExpectedFlaskStartup(line, browserUri))
                {
                    browserReady?.TrySetResult(true);
                }

                string snapshot;
                lock (outputLock)
                {
                    if (outputLines.Count >= MaxOutputLines)
                    {
                        outputLines.Dequeue();
                    }
                    outputLines.Enqueue(line);
                    snapshot = string.Join(Environment.NewLine, outputLines);
                }

                Dispatcher.BeginInvoke(() =>
                {
                    if (!_isClosing && p.RunGeneration == runGen)
                    {
                        p.LastOutput = snapshot;
                    }
                });
            }

            process = new Process
            {
                EnableRaisingEvents = true
            };
            process.StartInfo.FileName = "cmd.exe";
            process.StartInfo.Arguments = "/c " + p.Command;
            process.StartInfo.WorkingDirectory = p.FolderPath;
            process.StartInfo.UseShellExecute = false;
            process.StartInfo.CreateNoWindow = true;
            process.StartInfo.RedirectStandardOutput = true;
            process.StartInfo.RedirectStandardError = true;
            process.StartInfo.StandardOutputEncoding = Encoding.UTF8;
            process.StartInfo.StandardErrorEncoding = Encoding.UTF8;
            process.StartInfo.Environment["PYTHONIOENCODING"] = "utf-8";
            process.StartInfo.Environment["PYTHONUNBUFFERED"] = "1";

            process.OutputDataReceived += (_, args) => AppendOutput(args.Data);
            process.ErrorDataReceived += (_, args) => AppendOutput(args.Data);

            process.Exited += (_, _) =>
            {
                browserReady?.TrySetResult(false);
                int exitCode = 0;
                try
                {
                    process.WaitForExit(200);
                    exitCode = process.ExitCode;
                }
                catch
                {
                    // Ignore if handle is already closed
                }

                string finalSnapshot;
                lock (outputLock)
                {
                    finalSnapshot = string.Join(Environment.NewLine, outputLines);
                }

                Dispatcher.BeginInvoke(() =>
                {
                    if (_isClosing || !ReferenceEquals(p.Process, process))
                    {
                        return;
                    }

                    CleanupHandles(p, terminateJob: true);
                    if (!string.IsNullOrWhiteSpace(finalSnapshot) && p.RunGeneration == runGen)
                    {
                        p.LastOutput = finalSnapshot;
                    }
                    p.SetExitedState(exitCode);

                    if (p.IsOneTime && exitCode != 0)
                    {
                        string details = string.IsNullOrWhiteSpace(finalSnapshot)
                            ? "No console output was captured."
                            : finalSnapshot;
                        MessageBox.Show(
                            $"\"{p.Name}\" exited with code {exitCode}.\n\n{details}",
                            "Script Failed",
                            MessageBoxButton.OK,
                            MessageBoxImage.Warning);
                    }
                });
            };

            p.LastOutput = string.Empty;
            process.Start();
            AssignProcessToJobObject(jobHandle, process.Handle);

            p.JobHandle = jobHandle;
            p.Process = process;
            p.SetRunningState();

            process.BeginOutputReadLine();
            process.BeginErrorReadLine();

            if (browserUri is not null && browserReady is not null)
            {
                _ = WaitAndOpenBrowserAsync(p, runGen, browserUri, p.PreferFirefox, browserReady.Task);
            }
        }
        catch (Exception ex)
        {
            if (process is not null)
            {
                try { process.Dispose(); } catch { }
            }
            if (jobHandle != IntPtr.Zero)
            {
                CloseHandle(jobHandle);
            }
            p.JobHandle = IntPtr.Zero;
            p.Process = null;
            p.SetStoppedState();
            MessageBox.Show("Failed to start: " + ex.Message);
        }
    }

    private async Task WaitAndOpenBrowserAsync(ProjectModel p, int runGen, Uri uri, bool preferFirefox, Task<bool> startup)
    {
        bool ready;
        try
        {
            ready = await startup.WaitAsync(TimeSpan.FromSeconds(45));
        }
        catch (TimeoutException)
        {
            if (!_isClosing && p.RunGeneration == runGen && p.IsRunning)
            {
                MessageBox.Show(
                    $"{p.Name} did not report its expected URL. The browser was not opened. Check the project's last output for details.",
                    "Startup Not Confirmed", MessageBoxButton.OK, MessageBoxImage.Warning);
            }
            return;
        }

        if (!ready || _isClosing || p.RunGeneration != runGen || !p.IsRunning
            || p.Process is null || p.Process.HasExited)
        {
            return;
        }

        OpenUrlInBrowser(uri.AbsoluteUri, preferFirefox);
    }

    private static void OpenUrlInBrowser(string url, bool preferFirefox)
    {
        if (preferFirefox)
        {
            string? firefoxExe = FindFirefoxExecutable();
            if (!string.IsNullOrEmpty(firefoxExe))
            {
                try
                {
                    Process.Start(new ProcessStartInfo(firefoxExe, url) { UseShellExecute = false });
                    return;
                }
                catch
                {
                    // Fall through to command / default browser fallback
                }
            }

            try
            {
                Process.Start(new ProcessStartInfo("firefox", url) { UseShellExecute = true });
                return;
            }
            catch
            {
                // Fall back to default browser if Firefox isn't installed or on PATH
            }
        }

        try
        {
            Process.Start(new ProcessStartInfo(url) { UseShellExecute = true });
        }
        catch
        {
            // Non-fatal if browser launch fails
        }
    }

    private static string? FindFirefoxExecutable()
    {
        string?[] roots =
        [
            Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),
            Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86),
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData)
        ];

        foreach (string? root in roots)
        {
            if (string.IsNullOrWhiteSpace(root))
            {
                continue;
            }

            string direct = Path.Combine(root, "Mozilla Firefox", "firefox.exe");
            if (File.Exists(direct))
            {
                return direct;
            }

            string programs = Path.Combine(root, "Programs", "Mozilla Firefox", "firefox.exe");
            if (File.Exists(programs))
            {
                return programs;
            }
        }

        const string appPathsKey = @"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\firefox.exe";
        foreach (var hive in new[] { RegistryHive.CurrentUser, RegistryHive.LocalMachine })
        {
            foreach (var view in new[] { RegistryView.Registry64, RegistryView.Registry32 })
            {
                try
                {
                    using var baseKey = RegistryKey.OpenBaseKey(hive, view);
                    using var subKey = baseKey.OpenSubKey(appPathsKey);
                    string? path = (subKey?.GetValue(null) as string)?.Trim().Trim('"');
                    if (!string.IsNullOrEmpty(path) && File.Exists(path))
                    {
                        return path;
                    }
                }
                catch
                {
                    // Ignore registry access errors
                }
            }
        }

        return null;
    }

    private void StopProject(ProjectModel p)
    {
        CleanupHandles(p, terminateJob: true);
        p.SetStoppedState();
    }

    private static void CleanupHandles(ProjectModel p, bool terminateJob)
    {
        var proc = p.Process;
        p.Process = null;

        if (p.JobHandle != IntPtr.Zero)
        {
            if (terminateJob)
            {
                TerminateJobObject(p.JobHandle, 0);
            }
            CloseHandle(p.JobHandle);
            p.JobHandle = IntPtr.Zero;
        }

        if (proc is not null)
        {
            try { proc.CancelOutputRead(); } catch { }
            try { proc.CancelErrorRead(); } catch { }
            try { proc.Dispose(); } catch { }
        }
    }

    protected override void OnClosed(EventArgs e)
    {
        _isClosing = true;
        _suppressOrderSave = true;
        foreach (var project in Projects)
        {
            StopProject(project);
        }
        base.OnClosed(e);
    }

    public enum JobObjectInfoType
    {
        ExtendedLimitInformation = 9
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct JOBOBJECT_BASIC_LIMIT_INFORMATION
    {
        public long PerProcessUserTimeLimit;
        public long PerJobUserTimeLimit;
        public uint LimitFlags;
        public UIntPtr MinimumWorkingSetSize;
        public UIntPtr MaximumWorkingSetSize;
        public uint ActiveProcessLimit;
        public long Affinity;
        public uint PriorityClass;
        public uint SchedulingClass;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct IO_COUNTERS
    {
        public ulong ReadOperationCount;
        public ulong WriteOperationCount;
        public ulong OtherOperationCount;
        public ulong ReadTransferCount;
        public ulong WriteTransferCount;
        public ulong OtherTransferCount;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    {
        public JOBOBJECT_BASIC_LIMIT_INFORMATION BasicLimitInformation;
        public IO_COUNTERS IoInfo;
        public UIntPtr ProcessMemoryLimit;
        public UIntPtr JobMemoryLimit;
        public UIntPtr PeakProcessMemoryUsed;
        public UIntPtr PeakJobMemoryUsed;
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    private static extern IntPtr CreateJobObject(IntPtr lpJobAttributes, string? lpName);

    [DllImport("kernel32.dll")]
    private static extern bool SetInformationJobObject(
        IntPtr hJob,
        JobObjectInfoType JobObjectInfoClass,
        IntPtr lpJobObjectInfo,
        uint cbJobObjectInfoLength);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool AssignProcessToJobObject(IntPtr hJob, IntPtr hProcess);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool TerminateJobObject(IntPtr hJob, uint uExitCode);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool CloseHandle(IntPtr hObject);
}
