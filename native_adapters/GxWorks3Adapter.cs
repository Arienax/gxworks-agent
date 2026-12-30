// Copyright 2026 Arienax
// SPDX-License-Identifier: AGPL-3.0-only
// GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Xml;

internal sealed class GxWorks3Request
{
    public int protocol { get; set; }
    public string installation { get; set; }
    public string operation { get; set; }
    public string project_path { get; set; }
    public string save_path { get; set; }
    public string xml_path { get; set; }
    public bool? check_program { get; set; }
    public bool include_download_files { get; set; }
    public uint series { get; set; }
    public uint cpu { get; set; }
    public uint language { get; set; }
    public bool include_cpus { get; set; }
    public uint[] language_cpus { get; set; }
    public string[] devices { get; set; }
    public string comment_context { get; set; }
    public string comment_import_path { get; set; }
    public string declaration_import_path { get; set; }
    public string expected_cpu { get; set; }
    public GxWorks3ScenarioStep[] steps { get; set; }
}

internal sealed class GxWorks3ScenarioStep
{
    public Dictionary<string, object> writes { get; set; }
    public object wait_ms { get; set; }
    public string[] reads { get; set; }
}

internal sealed class GxWorks3Failure : Exception
{
    internal readonly string Code;
    internal GxWorks3Failure(string code, string message) : base(message) { Code = code; }
}

internal sealed class GxWorks3Adapter
{
    private const int Protocol = 2;
    private readonly string workspace;
    private readonly string cancellation;
    private readonly StreamWriter results;
    private readonly JavaScriptSerializer json = new JavaScriptSerializer();

    private GxWorks3Adapter(string workspace, StreamWriter results)
    {
        this.workspace = workspace;
        this.results = results;
        cancellation = Path.Combine(workspace, "cancel");
    }

    internal Stopwatch Begin()
    {
        CheckCancellation();
        return Stopwatch.StartNew();
    }

    internal void CheckCancellation()
    {
        if (File.Exists(cancellation))
            throw new GxWorks3Failure("cancelled", "The caller requested cancellation.");
    }

    internal void Record(string method, Stopwatch clock, int hr, int? code, object data)
    {
        Write(new { method, milliseconds = clock.Elapsed.TotalMilliseconds, hresult = hr, return_code = code, data });
    }

    private void Write(object value) { results.WriteLine(json.Serialize(value)); }

    private static string AbsolutePath(string path)
    {
        if (String.IsNullOrEmpty(path) || path.IndexOf('/') >= 0 ||
            path.StartsWith(@"\\?\", StringComparison.Ordinal) || path.StartsWith(@"\\.\", StringComparison.Ordinal) ||
            !String.Equals(path, Path.GetFullPath(path), StringComparison.OrdinalIgnoreCase))
            throw new GxWorks3Failure("invalid_path", "Use a normalized absolute Windows path.");
        return path;
    }

    private string ProjectFile(string path, string extension, bool existing)
    {
        path = AbsolutePath(path);
        if (!String.Equals(Path.GetDirectoryName(path), workspace, StringComparison.OrdinalIgnoreCase) ||
            !String.Equals(Path.GetExtension(path), extension, StringComparison.OrdinalIgnoreCase))
            throw new GxWorks3Failure("invalid_path", "Project and export files must be direct children of the worker directory.");
        if (Directory.Exists(path) || File.Exists(path) != existing ||
            (existing && (File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0))
            throw new GxWorks3Failure("invalid_path", "Unexpected file state in the worker directory.");
        return path;
    }

    internal void RecordXml(string path, int hr, int code)
    {
        bool valid = false;
        string root = null;
        if (hr >= 0 && (code == 0 || code == GxWorks3ComBridge.PartialXml) && File.Exists(path))
        {
            try
            {
                using (XmlReader reader = XmlReader.Create(path, new XmlReaderSettings { DtdProcessing = DtdProcessing.Prohibit, XmlResolver = null }))
                {
                    reader.MoveToContent();
                    if (reader.NodeType == XmlNodeType.Element) root = reader.LocalName;
                    while (reader.Read()) { }
                }
                valid = root != null;
            }
            catch (XmlException) { }
            catch (IOException) { }
        }
        Write(new { method = "xml_artifact", data = new {
            path, valid, root, bytes = File.Exists(path) ? new FileInfo(path).Length : 0
        } });
    }

    private void RecordProject(string path)
    {
        using (var file = File.OpenRead(path))
        using (var sha = SHA256.Create())
        {
            if (file.Length == 0)
                throw new GxWorks3Failure("empty_project", "GX Works3 did not save a nonempty project.");
            Write(new { method = "project_artifact", data = new {
                path, bytes = file.Length, sha256 = BitConverter.ToString(sha.ComputeHash(file)).Replace("-", "").ToLowerInvariant()
            } });
        }
    }

    private void Execute(GxWorks3Request request)
    {
        if (request == null || request.protocol != Protocol)
            throw new GxWorks3Failure("unsupported_protocol", "Expected GX Works3 adapter protocol " + Protocol + ".");
        switch (request.operation)
        {
            case "catalog":
                request.language_cpus = request.language_cpus ?? new uint[0];
                if (request.language_cpus.Length > 512)
                    throw new GxWorks3Failure("invalid_request", "Too many CPU language queries.");
                break;
            case "create":
                if (request.language == 3)
                    throw new GxWorks3Failure("unsupported_headless_sfc", "Headless SFC creation is unsupported.");
                if (request.language != 1 && request.language != 2 && request.language != 4 && request.language != UInt32.MaxValue)
                    throw new GxWorks3Failure("invalid_language", "Unsupported project language ID.");
                if (request.series == 10 && request.cpu >= 4145 && request.cpu <= 4147)
                    throw new GxWorks3Failure("parameter_only_target", "This target only supports parameter operations.");
                ProjectFile(request.project_path, ".gx3", false);
                if (request.comment_import_path != null)
                    ProjectFile(request.comment_import_path, ".xml", true);
                break;
            case "import_device_comments":
                ProjectFile(request.project_path, ".gx3", true);
                ProjectFile(request.comment_import_path, ".xml", true);
                break;
            case "compile_and_verify":
            case "build_and_verify":
                ProjectFile(request.project_path, ".gx3", true);
                ProjectFile(request.save_path, ".gx3", false);
                if (request.declaration_import_path != null)
                    ProjectFile(request.declaration_import_path, ".xml", true);
                break;
            case "import_project_declarations":
                ProjectFile(request.project_path, ".gx3", true);
                ProjectFile(request.declaration_import_path, ".xml", true);
                break;
            case "check_protection":
            case "inspect_cold":
                ProjectFile(request.project_path, ".gx3", true);
                break;
            case "verify_device_comments":
                ProjectFile(request.project_path, ".gx3", true);
                if (String.IsNullOrWhiteSpace(request.comment_context) || request.comment_context.Length > 256 ||
                    request.devices == null || request.devices.Length == 0 || request.devices.Length > 512 ||
                    request.devices.Any(device => device == null || !GxWorks3ComBridge.CommentAddress.IsMatch(device)))
                    throw new GxWorks3Failure("invalid_comments", "Expected a program context and up to 512 device addresses.");
                break;
            case "simulate_read":
                ProjectFile(request.project_path, ".gx3", true);
                if (request.devices == null || request.devices.Length == 0 || request.devices.Length > 512 ||
                    request.devices.Any(device => device == null || !GxWorks3ComBridge.DeviceAddress.IsMatch(device)))
                    throw new GxWorks3Failure("invalid_devices", "Use 1 to 512 unqualified simulator device addresses.");
                break;
            case "simulate_scenario":
                ProjectFile(request.project_path, ".gx3", true);
                GxWorks3ComBridge.ValidateScenario(request);
                break;
            default:
                throw new GxWorks3Failure("unsupported_operation", "Unknown GX Works3 adapter operation.");
        }
        if (request.xml_path != null)
            ProjectFile(request.xml_path, ".xml", false);

        string installation = AbsolutePath(request.installation);
        string dll = Path.Combine(installation, "GXW3Call.dll");
        string gui = Path.Combine(installation, "GXW3.exe");
        if (!File.Exists(dll) || !File.Exists(gui))
            throw new GxWorks3Failure("installation_unavailable", "GXW3.exe and GXW3Call.dll are required.");
        bool simulator = request.operation == "simulate_read" || request.operation == "simulate_scenario";
        if (simulator && request.include_download_files)
            throw new GxWorks3Failure("invalid_request", "Simulator requests cannot inspect download files.");
        ContainProcessTree();
        using (var mutex = new Mutex(false, @"Local\PlcAi.GxWorks3Adapter.Native"))
        {
            bool acquired;
            try { acquired = mutex.WaitOne(TimeSpan.FromSeconds(180)); }
            catch (AbandonedMutexException) { acquired = true; }
            if (!acquired)
                throw new GxWorks3Failure("native_worker_busy", "Another GX Works3 adapter is still running.");
            try
            {
                var clock = Begin();
                var guiSignature = WindowsNativeMetadata.VerifySignature(gui);
                var callSignature = WindowsNativeMetadata.VerifySignature(dll);
                Record("VendorAuthenticode", clock, 0, null, new { gxworks3 = guiSignature, gxw3call = callSignature });
                if (Environment.GetEnvironmentVariable("GX_REQUIRE_VENDOR_SIGNATURE") == "1" &&
                    (!guiSignature.valid || !callSignature.valid))
                    throw new GxWorks3Failure("invalid_vendor_signature", "GXW3.exe and GXW3Call.dll must both pass Authenticode verification.");
                var bridge = new GxWorks3ComBridge(this, dll, request.operation, request.include_download_files);
                if (request.operation == "catalog")
                    bridge.Catalog(request.include_cpus, request.language_cpus.Distinct().ToArray());
                else
                {
                    bridge.RunProject(request);
                    if (request.operation == "create" || request.operation == "import_device_comments" ||
                        request.operation == "import_project_declarations")
                        RecordProject(request.project_path);
                    if (request.operation == "compile_and_verify" || request.operation == "build_and_verify")
                        RecordProject(request.save_path);
                }
            }
            finally { mutex.ReleaseMutex(); }
        }
    }

    [STAThread]
    private static int Main(string[] args)
    {
        if (IntPtr.Size != 4 || args.Length != 2) return 2;
        try
        {
            string request = AbsolutePath(args[0]), result = AbsolutePath(args[1]);
            string workspace = Path.GetDirectoryName(request);
            if (!String.Equals(workspace, Path.GetDirectoryName(result), StringComparison.OrdinalIgnoreCase))
                return 2;
            using (var file = new FileStream(result, FileMode.CreateNew, FileAccess.Write, FileShare.Read))
            using (var writer = new StreamWriter(file, new UTF8Encoding(false)) { AutoFlush = true })
            {
                var worker = new GxWorks3Adapter(workspace, writer);
                try
                {
                    worker.Execute(worker.json.Deserialize<GxWorks3Request>(File.ReadAllText(request)));
                    worker.Write(new { method = "worker_complete", data = new { protocol = Protocol, status = "ok" } });
                    return 0;
                }
                catch (Exception error)
                {
                    var failure = error as GxWorks3Failure;
                    worker.Write(new { method = "worker_complete", data = new {
                        protocol = Protocol, status = "error", code = failure == null ? "worker_error" : failure.Code, message = error.Message
                    } });
                    return 1;
                }
            }
        }
        catch (Exception) { return 2; }
    }

    // Native Windows job ABI uses platform alignment rather than the GXW3Call packing.
    [StructLayout(LayoutKind.Sequential)]
    private struct BasicJobLimits
    {
        public long ProcessTime, JobTime;
        public uint Flags;
        public UIntPtr MinWorkingSet, MaxWorkingSet;
        public uint ActiveProcesses;
        public UIntPtr Affinity;
        public uint Priority, Scheduling;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct JobLimits
    {
        public BasicJobLimits Basic;
        public ulong ReadOperations, WriteOperations, OtherOperations, ReadBytes, WriteBytes, OtherBytes;
        public UIntPtr ProcessMemory, JobMemory, PeakProcessMemory, PeakJobMemory;
    }

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern IntPtr CreateJobObject(IntPtr attributes, IntPtr name);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool SetInformationJobObject(IntPtr job, int informationClass, ref JobLimits limits, uint bytes);
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
    [DllImport("kernel32.dll")]
    private static extern IntPtr GetCurrentProcess();
    [DllImport("kernel32.dll")]
    private static extern bool CloseHandle(IntPtr handle);

    private static void ContainProcessTree()
    {
        const uint killOnClose = 0x2000;
        const int extendedLimitInformation = 9;
        IntPtr job = CreateJobObject(IntPtr.Zero, IntPtr.Zero);
        if (job == IntPtr.Zero) throw new Win32Exception(Marshal.GetLastWin32Error());
        var limits = new JobLimits { Basic = new BasicJobLimits { Flags = killOnClose } };
        if (SetInformationJobObject(job, extendedLimitInformation, ref limits, (uint)Marshal.SizeOf(typeof(JobLimits))) &&
            AssignProcessToJobObject(job, GetCurrentProcess()))
            return; // The noninheritable handle closes at worker exit, including forced termination.
        int error = Marshal.GetLastWin32Error();
        CloseHandle(job);
        throw new GxWorks3Failure("process_containment_unavailable", new Win32Exception(error).Message);
    }
}
