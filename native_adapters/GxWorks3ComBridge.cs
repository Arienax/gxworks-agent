// Copyright 2026 Arienax
// SPDX-License-Identifier: AGPL-3.0-only
// GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using System.Threading;
using Microsoft.Win32;

internal sealed unsafe class GxWorks3ComBridge
{
    private const ushort CallTimeout = 30;
    private const int Hidden = 2;
    internal const int PartialXml = 0x1901;
    private const int AlreadySimulating = 0x1026;
    private static readonly string[] SimulatorDiagnostics = { "SD0", "SD203", "K4SM0", "K4SM400" };
    // The FX5UC menu alias saves and reports FX5U. iQ-R reports the exact model
    // including EN/P where applicable, with the CPU suffix removed.
    private static readonly HashSet<string> ScenarioCpuNames = new HashSet<string>(StringComparer.Ordinal)
    {
        "FX5S", "FX5U", "FX5UJ",
        "R00", "R01", "R02", "R04", "R08", "R16", "R32", "R120",
        "R04EN", "R08EN", "R16EN", "R32EN", "R120EN", "R08P", "R16P", "R32P", "R120P",
    };

    [StructLayout(LayoutKind.Sequential, Pack = 1)]
    private struct ProjectId { public fixed byte Bytes[32]; }
    [StructLayout(LayoutKind.Sequential, Pack = 4)]
    private struct MenuRow { public uint Id; public fixed char Name[22]; }
    [StructLayout(LayoutKind.Sequential, Pack = 2)]
    private struct PouName { public fixed char Name[257]; }

    [DllImport("ole32.dll")]
    private static extern int CoCreateInstance(ref Guid clsid, IntPtr outer, uint context, ref Guid iid, out IntPtr instance);

    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int Initialize(IntPtr self, IntPtr sender, IntPtr culture);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int ListSeries(IntPtr self, ProjectId* id, ushort timeout, out uint count, out IntPtr rows, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int ListMenu(IntPtr self, ProjectId* id, uint key, ushort timeout, out uint count, out IntPtr rows, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int Create(IntPtr self, IntPtr path, IntPtr title, int save, uint series, uint cpu, uint language, ushort timeout, int ui, ProjectId* id, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int Open(IntPtr self, IntPtr path, ushort timeout, int ui, ProjectId* id, ref int readOnly, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int ProjectOption(IntPtr self, ProjectId* id, int option, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int ProjectAction(IntPtr self, ProjectId* id, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int SaveAs(IntPtr self, ProjectId* id, IntPtr path, IntPtr title, int saveType, int inherit, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int GetFlag(IntPtr self, ProjectId* id, out int value, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int GetSimulationFlag(IntPtr self, ProjectId* id, out uint value, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int GetText(IntPtr self, ProjectId* id, out IntPtr value, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int Rebuild(IntPtr self, ProjectId* id, int labelAssignmentType, int checkProgram, out uint errors, out uint warnings, out uint checkWarnings, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int Build(IntPtr self, ProjectId* id, out uint errors, out uint warnings, out uint checkWarnings, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int GetNames(IntPtr self, ProjectId* id, int filter, out uint count, out IntPtr rows, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int GetDownloadFiles(IntPtr self, ProjectId* id, out uint count, out IntPtr rows, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int Export(IntPtr self, ProjectId* id, IntPtr path, int format, out int errors, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int GetDeviceComment(IntPtr self, ProjectId* id, IntPtr device, IntPtr context,
        int objectType, int properties, ref IntPtr text, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int ImportXml(IntPtr self, ProjectId* id, IntPtr path, int flags, int mode,
        IntPtr reserved, out int errors, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int ReadRandom(IntPtr self, ProjectId* id, IntPtr* addresses, uint count, ushort* values, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int OnlineState(IntPtr self, ProjectId* id, out int online, out int simulation, out IntPtr cpu, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int WriteRandom(IntPtr self, ProjectId* id, uint bits, uint words, uint doubleWords, uint quadWords,
        char* bitDevices, char* wordDevices, char* doubleWordDevices, char* quadWordDevices,
        ushort* bitValues, ushort* wordValues, uint* doubleWordValues, ulong* quadWordValues, out int code);

    private static readonly Interface Product = new Interface("Product", WindowsNativeMetadata.ProductClass, "7ad9a457-0428-4b0d-9bb0-7dd3267821f6");
    private static readonly Interface Project = new Interface("Project", WindowsNativeMetadata.ProjectClass, "e08d3c60-12e5-4f3c-9a79-315cfbfe3389");
    private static readonly Interface Session = new Interface("Session", WindowsNativeMetadata.SessionClass, "7ecae380-ec16-4562-a71b-3046455b5a7c");
    private static readonly Interface View = new Interface("View", WindowsNativeMetadata.ViewClass, "8bc7e5ad-7b5d-443d-8bd7-08a098327080");
    private static readonly Interface Communication = new Interface("Communication", WindowsNativeMetadata.CommunicationClass, "69f228f8-5ec3-4dc6-b870-63dc1a258aee");
    internal static readonly Regex DeviceAddress = new Regex(@"\A(?:K4(?:SM|M|Y)|[A-Za-z]{1,6})[0-9A-Fa-f]{1,8}\z", RegexOptions.CultureInvariant);
    internal static readonly Regex CommentAddress = new Regex(@"\A[A-Za-z]{1,6}[0-9A-Fa-f]{1,8}(\.[0-9A-Fa-f])?\z", RegexOptions.CultureInvariant);

    private readonly GxWorks3Adapter worker;
    private readonly string callDll;
    private readonly GxWorks3TypeLibContract typeLibrary;

    // The packed array has a different stride and size offset from the TypeLib.
    [StructLayout(LayoutKind.Sequential, Pack = 1)]
    private struct PackedDownloadFile
    {
        public ushort Type;
        public fixed char Name[257];
        public int Drive;
        public fixed sbyte Password[33];
        public ulong Size;
    }

    internal GxWorks3ComBridge(GxWorks3Adapter worker, string callDll, string operation, bool includeDownloadFiles)
    {
        this.worker = worker;
        this.callDll = callDll;
        var interfaces = new[] { Product, Project, Session, View, Communication }
            .Where(contract => GxWorks3TypeLibContract.RequiresInterface(operation, contract.Name)).ToArray();
        foreach (var contract in interfaces) RequireRegisteredServer(contract);
        typeLibrary = GxWorks3TypeLibContract.Load(callDll, operation,
            interfaces.ToDictionary(contract => contract.Name, contract => contract.InterfaceId), includeDownloadFiles);
    }

    private sealed class Interface
    {
        internal readonly string Name;
        internal readonly Guid ClassId, InterfaceId;

        internal Interface(string name, string clsid, string iid)
        {
            Name = name;
            ClassId = new Guid(clsid);
            InterfaceId = new Guid(iid);
        }
    }

    private sealed class ComPtr : IDisposable
    {
        internal readonly IntPtr Value;
        private readonly Interface contract;
        private readonly GxWorks3TypeLibContract typeLibrary;

        internal ComPtr(IntPtr value, Interface contract, GxWorks3TypeLibContract typeLibrary)
        {
            Value = value;
            this.contract = contract;
            this.typeLibrary = typeLibrary;
        }
        internal T Method<T>(string method) where T : class
        {
            int offset = typeLibrary.Offset(contract.Name, method);
            IntPtr pointer = Marshal.ReadIntPtr(Marshal.ReadIntPtr(Value), offset);
            if (pointer == IntPtr.Zero)
                throw new GxWorks3Failure("typelib_contract_mismatch", contract.Name + "." + method + " has no callable entry.");
            return (T)(object)Marshal.GetDelegateForFunctionPointer(pointer, typeof(T));
        }
        public void Dispose() { Marshal.Release(Value); }
    }

    private sealed class TextArgument : IDisposable
    {
        internal readonly IntPtr Value;
        internal TextArgument(string text) { Value = Marshal.StringToBSTR(text); }
        public void Dispose() { Marshal.FreeBSTR(Value); }
    }

    private sealed class NativeOutput : IDisposable
    {
        internal readonly IntPtr Value;
        internal NativeOutput(int size)
        {
            byte[] zeroes = new byte[checked(size + 64 * 1024)];
            Value = Marshal.AllocHGlobal(zeroes.Length);
            Marshal.Copy(zeroes, 0, Value, zeroes.Length);
        }
        public void Dispose() { Marshal.FreeHGlobal(Value); }
    }

    private void RequireRegisteredServer(Interface contract)
    {
        using (RegistryKey classes = RegistryKey.OpenBaseKey(RegistryHive.ClassesRoot, RegistryView.Registry32))
        {
            string registered = WindowsNativeMetadata.RegisteredServer(classes, contract.ClassId);
            if (!WindowsNativeMetadata.IsSamePath(registered, callDll))
                throw new GxWorks3Failure("com_installation_mismatch", "The x86 COM registration does not select the requested GXW3Call.dll.");
        }
    }

    private ComPtr Activate(Interface contract)
    {
        RequireRegisteredServer(contract);
        Guid clsid = contract.ClassId, iid = contract.InterfaceId;
        var clock = worker.Begin();
        IntPtr instance;
        int hr = CoCreateInstance(ref clsid, IntPtr.Zero, 1, ref iid, out instance);
        worker.Record(contract.Name + ".CoCreateInstance", clock, hr, null, null);
        Marshal.ThrowExceptionForHR(hr);
        var com = new ComPtr(instance, contract, typeLibrary);
        try
        {
            using (var culture = new TextArgument("en-US"))
            {
                clock = worker.Begin();
                hr = com.Method<Initialize>("InitializeEX")(com.Value, IntPtr.Zero, culture.Value);
                worker.Record(contract.Name + ".InitializeEX", clock, hr, null, null);
                Marshal.ThrowExceptionForHR(hr);
            }
            return com;
        }
        catch { com.Dispose(); throw; }
    }

    private static bool Succeeded(int hr, int code) { return hr >= 0 && code == 0; }

    private static void Require(int hr, int code, string method)
    {
        if (!Succeeded(hr, code))
            throw new GxWorks3Failure("native_call_failed", method + " failed.");
    }

    private static string ReadName(char* start, int capacity)
    {
        int length = 0;
        while (length < capacity && start[length] != '\0') length++;
        return new string(start, 0, length);
    }

    private sealed class MenuItem
    {
        public uint id { get; set; }
        public string name { get; set; }
    }

    private static MenuItem[] CopyMenu(int hr, int code, uint count, IntPtr rows)
    {
        if (!Succeeded(hr, code) || count > 4096 || (count > 0 && rows == IntPtr.Zero))
            return new MenuItem[0];
        var items = new MenuItem[count];
        var native = (MenuRow*)rows;
        // Copy DLL-owned arrays before the next call on this interface.
        for (int index = 0; index < items.Length; index++)
            items[index] = new MenuItem { id = native[index].Id, name = ReadName(native[index].Name, 22) };
        return items;
    }

    internal void Catalog(bool includeCpus, uint[] languageCpus)
    {
        using (var output = new NativeOutput(sizeof(ProjectId)))
        using (var com = Activate(Product))
        {
            var id = (ProjectId*)output.Value;
            if (includeCpus)
            {
                var clock = worker.Begin();
                uint count;
                IntPtr rows;
                int code;
                int hr = com.Method<ListSeries>("GetPlcSeriesList")(com.Value, id, CallTimeout, out count, out rows, out code);
                var series = CopyMenu(hr, code, count, rows);
                worker.Record("GetPlcSeriesList", clock, hr, code, new { count, items = series });
                Require(hr, code, "GetPlcSeriesList");
                if (series.Length == 0)
                    throw new GxWorks3Failure("invalid_catalog", "No GX Works3 series were returned.");
                foreach (MenuItem entry in series)
                    ReadMenu(com, id, "GetPlcTypeList", entry.id);
            }
            foreach (uint cpu in languageCpus)
                ReadMenu(com, id, "GetLanguageTypeList", cpu);
        }
    }

    private void ReadMenu(ComPtr com, ProjectId* id, string method, uint key)
    {
        var clock = worker.Begin();
        uint count;
        IntPtr rows;
        int code;
        int hr = com.Method<ListMenu>(method)(com.Value, id, key, CallTimeout, out count, out rows, out code);
        var items = CopyMenu(hr, code, count, rows);
        worker.Record(method, clock, hr, code, new { key, count, items });
        Require(hr, code, method);
        if (count != items.Length)
            throw new GxWorks3Failure("invalid_catalog", method + " returned an invalid table.");
    }

    [ComImport, Guid("00000002-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IMalloc
    {
        [PreserveSig] IntPtr Alloc(UIntPtr bytes);
        [PreserveSig] IntPtr Realloc(IntPtr block, UIntPtr bytes);
        [PreserveSig] void Free(IntPtr block);
        [PreserveSig] UIntPtr GetSize(IntPtr block);
        [PreserveSig] int DidAlloc(IntPtr block);
        [PreserveSig] void HeapMinimize();
    }

    [DllImport("ole32.dll")]
    private static extern int CoGetMalloc(uint context, out IMalloc allocator);

    private static ulong? DownloadAllocationSize(IntPtr rows)
    {
        IMalloc allocator;
        if (CoGetMalloc(1, out allocator) < 0 || allocator == null) return null;
        try
        {
            if (allocator.DidAlloc(rows) != 1) return null;
            return allocator.GetSize(rows).ToUInt64();
        }
        finally { Marshal.ReleaseComObject(allocator); }
    }

    private static void RequireDownloadLayout()
    {
        if (Environment.GetEnvironmentVariable("GX_GXW3_ALLOW_PACKED_DOWNLOAD_FILES") != "1" ||
            sizeof(PackedDownloadFile) != 561 || Marshal.OffsetOf(typeof(PackedDownloadFile), "Size").ToInt32() != 553)
            throw new GxWorks3Failure("download_layout_unconfirmed",
                "Download records require the packed layout and GX_GXW3_ALLOW_PACKED_DOWNLOAD_FILES=1.");
    }

    internal void RunProject(GxWorks3Request request)
    {
        if (request.include_download_files) RequireDownloadLayout();
        using (var output = new NativeOutput(sizeof(ProjectId)))
        using (var com = Activate(Project))
        using (var path = new TextArgument(request.project_path))
        using (var title = new TextArgument(""))
        {
            var id = (ProjectId*)output.Value;
            bool opened = false;
            try
            {
                var clock = worker.Begin();
                int code, hr;
                if (request.operation == "create")
                {
                    hr = com.Method<Create>("CreateNewProject")(com.Value, path.Value, title.Value, 0, request.series,
                        request.cpu, request.language, CallTimeout, Hidden, id, out code);
                    opened = Succeeded(hr, code);
                    worker.Record("CreateNewProject", clock, hr, code, new {
                        path = request.project_path, request.series, request.cpu, request.language, user_interface_mode = Hidden
                    });
                    Require(hr, code, "CreateNewProject");
                    if (request.comment_import_path != null)
                        ImportDeviceComments(com, id, request.comment_import_path);
                    SaveProject(com, id, request.project_path);
                    return;
                }

                int readOnly = request.operation == "check_protection" ? 1 : 0;
                hr = com.Method<Open>("OpenProject")(com.Value, path.Value, CallTimeout, Hidden, id, ref readOnly, out code);
                opened = Succeeded(hr, code);
                worker.Record("OpenProject", clock, hr, code, new { path = request.project_path, read_only = readOnly != 0, user_interface_mode = Hidden });
                Require(hr, code, "OpenProject");
                CheckBlockProtection(com, id);
                if (request.operation == "check_protection") return;

                bool compiled = IsCompiled(com, id, "open");
                string cpu = ReadCpu(com, id);
                if (cpu.StartsWith("RJ72GF15-T2", StringComparison.OrdinalIgnoreCase))
                    throw new GxWorks3Failure(request.operation == "simulate_scenario" ? "unsupported_simulator_cpu" : "parameter_only_target",
                        "This target only supports parameter operations.");

                switch (request.operation)
                {
                    case "compile_and_verify":
                    case "build_and_verify":
                        if (request.declaration_import_path != null)
                        {
                            if (readOnly != 0)
                                throw new GxWorks3Failure("read_only_project", "GX Works3 opened the project read-only.");
                            ImportProjectXml(com, id, request.declaration_import_path, 0, "function_reimport_failed");
                        }
                        CompileAndSave(com, id, request, title);
                        break;
                    case "inspect_cold":
                        ReadPous(com, id);
                        if (request.include_download_files && compiled)
                            ReadPouDownloadFiles(com, id);
                        ExportIfRequested(com, id, request.xml_path);
                        if (request.devices != null && request.devices.Length > 0)
                            ReadDeviceComments(com, id, request.comment_context, request.devices);
                        break;
                    case "verify_device_comments":
                        ReadDeviceComments(com, id, request.comment_context, request.devices);
                        break;
                    case "import_project_declarations":
                        if (readOnly != 0)
                            throw new GxWorks3Failure("read_only_project", "GX Works3 opened the project read-only.");
                        ImportProjectXml(com, id, request.declaration_import_path, 0, "declaration_import_failed");
                        SaveProject(com, id, request.project_path);
                        break;
                    case "import_device_comments":
                        if (readOnly != 0)
                            throw new GxWorks3Failure("read_only_project", "GX Works3 opened the project read-only.");
                        ImportDeviceComments(com, id, request.comment_import_path);
                        SaveProject(com, id, request.project_path);
                        break;
                    case "simulate_read":
                    case "simulate_scenario":
                        if (request.operation == "simulate_scenario" &&
                            Regex.IsMatch(cpu, @"(?:P?SF)(?:CPU)?$", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant))
                            throw new GxWorks3Failure("GX3_PROTECTED", "The safety CPU's native project is protected.");
                        if (request.expected_cpu != null && !String.Equals(cpu, request.expected_cpu, StringComparison.OrdinalIgnoreCase))
                            throw new GxWorks3Failure("simulator_cpu_mismatch", "The opened CPU did not match the sampling request.");
                        if (!compiled)
                            throw new GxWorks3Failure("uncompiled_project", "Simulator3 requires a compiled project.");
                        Simulate(id, cpu, request.devices, request.operation == "simulate_scenario" ? request.steps : null);
                        break;
                }
            }
            finally
            {
                if (opened || HasProjectId(id))
                {
                    var clock = Stopwatch.StartNew();
                    int code;
                    int hr = com.Method<ProjectOption>("CloseProject")(com.Value, id, 0, out code);
                    worker.Record("CloseProject", clock, hr, code, null);
                }
            }
        }
    }

    private static bool HasProjectId(ProjectId* id)
    {
        for (int index = 0; index < sizeof(ProjectId); index++)
            if (id->Bytes[index] != 0) return true;
        return false;
    }

    private bool IsCompiled(ComPtr com, ProjectId* id, string phase)
    {
        var clock = worker.Begin();
        int raw, code;
        int hr = com.Method<GetFlag>("IsProjectCompiled")(com.Value, id, out raw, out code);
        worker.Record("IsProjectCompiled", clock, hr, code, new { phase, compiled = Succeeded(hr, code) ? (bool?)(raw != 0) : null });
        Require(hr, code, "IsProjectCompiled");
        return raw != 0;
    }

    private string ReadCpu(ComPtr com, ProjectId* id)
    {
        var clock = worker.Begin();
        IntPtr text;
        int code;
        int hr = com.Method<GetText>("GetPlcTypeString")(com.Value, id, out text, out code);
        string name;
        try { name = text == IntPtr.Zero ? null : Marshal.PtrToStringBSTR(text); }
        finally { if (text != IntPtr.Zero) Marshal.FreeBSTR(text); }
        worker.Record("GetPlcTypeString", clock, hr, code, new { name });
        Require(hr, code, "GetPlcTypeString");
        if (String.IsNullOrWhiteSpace(name))
            throw new GxWorks3Failure("missing_cpu", "The project did not return its CPU name.");
        return name;
    }

    private void CheckBlockProtection(ComPtr com, ProjectId* id)
    {
        const string method = "GetPOUsLockedByBlockPassword";
        const int filter = 0;
        uint count;
        IntPtr rows;
        int code;
        var clock = worker.Begin();
        int hr = com.Method<GetNames>(method)(com.Value, id, filter, out count, out rows, out code);
        // The count is sufficient. Never enumerate or return protected object names.
        worker.Record(method, clock, hr, code, new { filter, count });
        if (hr != 0 || code != 0 || (count > 0 && rows == IntPtr.Zero))
            throw new GxWorks3Failure("GX3_PROTECTION_UNKNOWN", "Could not determine the POU protection state.");
        if (count != 0)
            throw new GxWorks3Failure("GX3_BLOCK_PASSWORD_PROTECTED", "The project contains locked POUs.");
    }

    private void ReadPous(ComPtr com, ProjectId* id)
    {
        const int filter = 0;
        var clock = worker.Begin();
        uint count;
        IntPtr rows;
        int code;
        int hr = com.Method<GetNames>("GetPOUNames")(com.Value, id, filter, out count, out rows, out code);
        var names = new List<string>();
        if (Succeeded(hr, code) && count <= 4096 && rows != IntPtr.Zero)
        {
            var native = (PouName*)rows;
            for (int index = 0; index < count; index++)
                names.Add(ReadName(native[index].Name, 257));
        }
        worker.Record("GetPOUNames", clock, hr, code, new { filter, count, names });
        Require(hr, code, "GetPOUNames");
        if (count != names.Count)
            throw new GxWorks3Failure("invalid_pou_list", "GetPOUNames returned an invalid table.");
    }

    private void CompileAndSave(ComPtr com, ProjectId* id, GxWorks3Request request, TextArgument title)
    {
        const int assignment = 2, saveType = 0;
        int check = (request.check_program ?? true) ? 1 : 0;
        var clock = worker.Begin();
        uint errors, warnings, checkWarnings;
        int code;
        bool incremental = request.operation == "build_and_verify";
        string method = incremental ? "BuildProject" : "RebuildProject";
        int hr = incremental
            ? com.Method<Build>(method)(com.Value, id, out errors, out warnings, out checkWarnings, out code)
            : com.Method<Rebuild>(method)(com.Value, id, assignment, check, out errors, out warnings, out checkWarnings, out code);
        worker.Record(method, clock, hr, code, new { errors, warnings, checkWarnings,
            label_assignment_type = incremental ? (int?)null : assignment, check_program = incremental ? (int?)null : check });
        bool compiled = IsCompiled(com, id, incremental ? "after_build" : "after_rebuild");
        Require(hr, code, method);
        if (errors != 0 || !compiled)
            throw new GxWorks3Failure("compile_failed", "The project did not compile successfully.");
        ReadPous(com, id);
        if (request.include_download_files)
            ReadPouDownloadFiles(com, id);
        using (var path = new TextArgument(request.save_path))
        {
            clock = worker.Begin();
            hr = com.Method<SaveAs>("SaveAsProject")(com.Value, id, path.Value, title.Value, saveType, 0, out code);
            worker.Record("SaveAsProject", clock, hr, code, new { path = request.save_path, save_type = saveType });
            Require(hr, code, "SaveAsProject");
        }
        ExportIfRequested(com, id, request.xml_path);
    }

    private void ReadPouDownloadFiles(ComPtr com, ProjectId* id)
    {
        const int nameCapacity = 257;
        int stride = sizeof(PackedDownloadFile);
        var clock = worker.Begin();
        uint count;
        IntPtr rows;
        int code;
        int hr = com.Method<GetDownloadFiles>("GetFileListForDownload")(com.Value, id, out count, out rows, out code);
        var files = new List<object>();
        bool valid = count <= 4096 && (count == 0 || rows != IntPtr.Zero);
        ulong? allocation = rows == IntPtr.Zero ? null : DownloadAllocationSize(rows);
        try
        {
            if (Succeeded(hr, code) && valid)
            {
                // A larger allocation may contain padding or a different record layout.
                if (count > 0 && allocation != (ulong)count * (ulong)stride)
                    throw new GxWorks3Failure("download_layout_unconfirmed",
                        "The download list allocation does not confirm the packed record size.");
                for (int index = 0; index < count; index++)
                {
                    var row = (PackedDownloadFile*)IntPtr.Add(rows, index * stride);
                    ushort type = row->Type;
                    if (type != 16 && type != 36) continue; // FB and FUN files
                    string name = ReadName(row->Name, nameCapacity);
                    ulong bytes = row->Size;
                    if (name.Length == 0 || name.Length == nameCapacity || bytes > Int64.MaxValue)
                    {
                        valid = false;
                        break;
                    }
                    files.Add(new { name, type, bytes });
                }
            }
        }
        finally
        {
            if (allocation.HasValue) Marshal.FreeCoTaskMem(rows);
        }
        worker.Record("GetFileListForDownload", clock, hr, code, new { count, valid, files,
            layout_source = "allocation_checked_packed_opt_in", typelib_size = typeLibrary.DownloadRecordSize,
            typelib_file_size_offset = typeLibrary.DownloadFileSizeOffset, runtime_stride = stride,
            runtime_file_size_offset = Marshal.OffsetOf(typeof(PackedDownloadFile), "Size").ToInt32() });
        Require(hr, code, "GetFileListForDownload");
        if (!valid)
            throw new GxWorks3Failure("invalid_download_file_list", "GX Works3 returned an invalid download file list.");
    }

    private void ExportIfRequested(ComPtr com, ProjectId* id, string xmlPath)
    {
        if (xmlPath == null) return;
        using (var path = new TextArgument(xmlPath))
        {
            var clock = worker.Begin();
            int errors, code;
            int hr = com.Method<Export>("ExportProjectXml")(com.Value, id, path.Value, 0, out errors, out code);
            worker.Record("ExportProjectXml", clock, hr, code, new { path = xmlPath, errors });
            worker.RecordXml(xmlPath, hr, code);
        }
    }

    private void ReadDeviceComments(ComPtr com, ProjectId* id, string context, string[] devices)
    {
        const int programContext = 0x800, commentProperties = -1;
        using (var owner = new TextArgument(context))
        foreach (string device in devices)
        using (var name = new TextArgument(device))
        {
            var clock = worker.Begin();
            IntPtr text = IntPtr.Zero;
            int code;
            int hr = com.Method<GetDeviceComment>("GetLabelDeviceComment")(com.Value, id, name.Value, owner.Value,
                programContext, commentProperties, ref text, out code);
            try
            {
                worker.Record("GetLabelDeviceComment", clock, hr, code, new {
                    device, context, text = text == IntPtr.Zero ? null : Marshal.PtrToStringBSTR(text)
                });
            }
            finally { if (text != IntPtr.Zero) Marshal.FreeBSTR(text); }
        }
    }

    private void ImportDeviceComments(ComPtr com, ProjectId* id, string xmlPath)
    {
        ImportProjectXml(com, id, xmlPath, 0x20, "comment_import_failed");
    }

    private void ImportProjectXml(ComPtr com, ProjectId* id, string xmlPath, int importFlags, string errorCode)
    {
        const int importMode = 1;
        using (var path = new TextArgument(xmlPath))
        using (var reserved = new TextArgument(""))
        {
            var clock = worker.Begin();
            int errors, code;
            int hr = com.Method<ImportXml>("ImportProjectXml")(com.Value, id, path.Value, importFlags, importMode,
                reserved.Value, out errors, out code);
            worker.Record("ImportProjectXml", clock, hr, code, new { errors, importMode, importFlags });
            Require(hr, code, "ImportProjectXml");
            if (errors != 0)
                throw new GxWorks3Failure(errorCode, "GX Works3 reported errors importing the project XML.");
        }
    }

    private void SaveProject(ComPtr com, ProjectId* id, string projectPath)
    {
        var clock = worker.Begin();
        int code;
        int hr = com.Method<ProjectAction>("SaveProject")(com.Value, id, out code);
        worker.Record("SaveProject", clock, hr, code, new { path = projectPath });
        Require(hr, code, "SaveProject");
    }

    internal static void ValidateScenario(GxWorks3Request request)
    {
        if (!ScenarioCpuNames.Contains(request.expected_cpu))
            throw new GxWorks3Failure("unsupported_simulator_cpu", "Scenario writes require a verified iQ-F or iQ-R CPU.");
        if (request.steps == null || request.steps.Length < 1 || request.steps.Length > 32)
            throw new GxWorks3Failure("invalid_scenario", "Provide 1 to 32 scenario steps.");
        string io = request.expected_cpu.StartsWith("FX5", StringComparison.Ordinal) ? "[0-7]" : "[0-9A-F]";
        string bit = "(?:[XY]" + io + "{1,8}|[ML][0-9]{1,8}|B[0-9A-F]{1,8})";
        string word = "(?:[DR][0-9]{1,8}|W[0-9A-F]{1,8})";
        var bitAddress = new Regex(@"\A" + bit + @"\z", RegexOptions.CultureInvariant);
        var wordAddress = new Regex(@"\A" + word + @"\z", RegexOptions.CultureInvariant);
        var readAddress = new Regex(@"\A(?:" + word + @"|SD[0-9]{1,8}|K4(?:" + bit + @"|SM[0-9]{1,8}))\z",
            RegexOptions.CultureInvariant);
        int totalWait = 0;
        foreach (var step in request.steps)
        {
            if (step == null || (step.wait_ms != null && !(step.wait_ms is int)))
                throw new GxWorks3Failure("invalid_scenario", "Each step requires an integer wait_ms when supplied.");
            int wait = (int)(step.wait_ms ?? 150);
            totalWait += wait;
            if (wait < 0 || wait > 15000 || totalWait > 45000)
                throw new GxWorks3Failure("invalid_scenario", "Waits must be 0 to 15000 ms per step and at most 45000 ms total.");
            if (step.reads != null && (step.reads.Length > 64 || step.reads.Any(d => d == null || !readAddress.IsMatch(d))))
                throw new GxWorks3Failure("invalid_devices", "Expected up to 64 native scenario read addresses.");
            if (step.writes == null) continue;
            if (step.writes.Count > 64)
                throw new GxWorks3Failure("invalid_devices", "Write at most 64 scenario devices per step.");
            foreach (var write in step.writes)
            {
                bool isBit = bitAddress.IsMatch(write.Key);
                if (!isBit && !wordAddress.IsMatch(write.Key))
                    throw new GxWorks3Failure("invalid_devices", "Invalid scenario write address " + write.Key + ". SM/SD are read-only.");
                var value = write.Value;
                if (!(isBit && value is bool) && (!(value is int) ||
                    (isBit ? (int)value < 0 || (int)value > 1 : (int)value < -32768 || (int)value > 65535)))
                    throw new GxWorks3Failure("invalid_device_value", "Invalid scenario value for " + write.Key + ".");
            }
        }
    }

    private bool IsSimulation(ComPtr session, ProjectId* id)
    {
        var clock = worker.Begin();
        uint raw;
        int code;
        int hr = session.Method<GetSimulationFlag>("IsSimulation")(session.Value, id, out raw, out code);
        worker.Record("IsSimulation", clock, hr, code, new { active = Succeeded(hr, code) && raw != 0 });
        Require(hr, code, "IsSimulation");
        return raw != 0;
    }

    private void Simulate(ProjectId* id, string cpu, string[] devices, GxWorks3ScenarioStep[] steps)
    {
        using (var view = Activate(View))
        using (var session = Activate(Session))
        {
            var clock = worker.Begin();
            int code;
            bool ownsSimulator = false;
            try
            {
                int hr = view.Method<ProjectOption>("StartSimulator")(view.Value, id, 0, out code);
                worker.Record("StartSimulator", clock, hr, code, new { already_running = hr >= 0 && code == AlreadySimulating });
                if (hr >= 0 && code == AlreadySimulating)
                    throw new GxWorks3Failure("simulator_already_running", "Simulator3 already has a session.");
                Require(hr, code, "StartSimulator");
                ownsSimulator = true;

                if (!IsSimulation(session, id))
                    throw new GxWorks3Failure("simulation_inactive", "The project did not enter Simulator3.");
                using (var communication = Activate(Communication))
                {
                    CheckSimulatorCpu(communication, id);
                    if (steps == null)
                        ReadDeviceWords(communication, id, devices, "sample");
                    else
                        RunScenario(communication, session, id, cpu, ownsSimulator, steps);
                }
            }
            finally
            {
                if (ownsSimulator)
                {
                    clock = Stopwatch.StartNew();
                    int hr = view.Method<ProjectAction>("StopSimulator")(view.Value, id, out code);
                    worker.Record("StopSimulator", clock, hr, code, null);
                }
            }
        }
    }

    private void RequireIsolatedSimulator(ComPtr com, ComPtr session, ProjectId* id, string cpu, bool ownsSimulator)
    {
        if (!ownsSimulator || !IsSimulation(session, id))
            throw new GxWorks3Failure("simulation_inactive", "Scenario writes require a Simulator3 session started by this worker.");
        var clock = worker.Begin();
        int online, simulation, code;
        IntPtr onlineCpu;
        int hr = com.Method<OnlineState>("IsPlcOnline")(com.Value, id, out online, out simulation, out onlineCpu, out code);
        string target;
        try { target = Marshal.PtrToStringBSTR(onlineCpu); }
        finally { Marshal.FreeBSTR(onlineCpu); }
        worker.Record("IsPlcOnline", clock, hr, code, new { online, simulation, cpu = target });
        Require(hr, code, "IsPlcOnline");
        if (online == 0 || simulation == 0 || !String.Equals(target, cpu, StringComparison.OrdinalIgnoreCase))
            throw new GxWorks3Failure("simulation_inactive", "The communication endpoint did not confirm the owned Simulator3 CPU.");
    }

    private void WriteSimulatorDevices(ComPtr com, ComPtr session, ProjectId* id, string cpu, bool ownsSimulator,
        Dictionary<string, object> writes)
    {
        var bitDevices = new List<string>();
        var wordDevices = new List<string>();
        var bitValues = new List<ushort>();
        var wordValues = new List<ushort>();
        foreach (var write in writes)
        {
            ushort value = unchecked((ushort)Convert.ToInt32(write.Value));
            if ("XMYBL".IndexOf(write.Key[0]) >= 0)
            {
                bitDevices.Add(write.Key);
                bitValues.Add(value);
            }
            else
            {
                wordDevices.Add(write.Key);
                wordValues.Add(value);
            }
        }
        // Each group is a sequence of NUL-terminated UTF-16 addresses, one ushort value per point.
        string bits = String.Join("\0", bitDevices) + "\0", words = String.Join("\0", wordDevices) + "\0";
        ushort[] bitArray = bitValues.ToArray(), wordArray = wordValues.ToArray();
        RequireIsolatedSimulator(com, session, id, cpu, ownsSimulator);
        var clock = worker.Begin();
        int code;
        int hr = com.Method<ProjectAction>("DeviceWriteOpen")(com.Value, id, out code);
        worker.Record("DeviceWriteOpen", clock, hr, code, null);
        Require(hr, code, "DeviceWriteOpen");
        bool written = false;
        try
        {
            clock = worker.Begin();
            fixed (char* bitNames = bits, wordNames = words)
            fixed (ushort* bitData = bitArray, wordData = wordArray)
                hr = com.Method<WriteRandom>("DeviceWriteRun")(com.Value, id, (uint)bitArray.Length, (uint)wordArray.Length, 0, 0,
                    bitNames, wordNames, null, null, bitData, wordData, null, null, out code);
            worker.Record("DeviceWriteRun", clock, hr, code, new { bit_devices = bitDevices, word_devices = wordDevices });
            if (!Succeeded(hr, code))
                throw new GxWorks3Failure("simulator_write_failed",
                    "Simulator3 rejected the write. Check the listed devices and the CPU's parameters, including file register allocation for R.");
            written = true;
        }
        finally
        {
            clock = Stopwatch.StartNew();
            hr = com.Method<ProjectAction>("DeviceWriteClose")(com.Value, id, out code);
            worker.Record("DeviceWriteClose", clock, hr, code, null);
            if (written) Require(hr, code, "DeviceWriteClose");
        }
    }

    private void RunScenario(ComPtr com, ComPtr session, ProjectId* id, string cpu, bool ownsSimulator,
        GxWorks3ScenarioStep[] steps)
    {
        for (int index = 0; index < steps.Length; index++)
        {
            var step = steps[index];
            var clock = worker.Begin();
            bool completed = false;
            try
            {
                if (step.writes != null && step.writes.Count > 0)
                    WriteSimulatorDevices(com, session, id, cpu, ownsSimulator, step.writes);
                int wait = (int)(step.wait_ms ?? 150);
                var elapsed = Stopwatch.StartNew();
                while (elapsed.ElapsedMilliseconds < wait)
                {
                    worker.CheckCancellation();
                    int remaining = wait - (int)elapsed.ElapsedMilliseconds;
                    if (remaining > 0) Thread.Sleep(Math.Min(remaining, 100));
                }
                CheckSimulatorCpu(com, id, "diagnostics:" + index, false);
                if (step.reads != null && step.reads.Length > 0)
                    ReadDeviceWords(com, id, step.reads, "sample:" + index);
                completed = true;
            }
            finally
            {
                worker.Record("ScenarioStep", clock, 0, null, new { index, completed });
            }
        }
    }

    private void CheckSimulatorCpu(ComPtr com, ProjectId* id, string phase = "diagnostics", bool starting = true)
    {
        ushort[] words = ReadDeviceWords(com, id, SimulatorDiagnostics, phase);
        // SM403 can still be off during the first scan after Simulator3 starts.
        for (int retry = 0; starting && retry < 2 && words[0] == 0 && (words[2] & 1) == 0
             && (words[1] & 0xF) == 0 && (words[3] & 8) == 0; retry++)
        {
            Thread.Sleep(150);
            words = ReadDeviceWords(com, id, SimulatorDiagnostics, phase);
        }
        if (words[0] != 0 || (words[2] & 1) != 0)
            throw new GxWorks3Failure("simulator_cpu_error", String.Format("Simulator3 reported a CPU error (SD0=0x{0:X4}).", words[0]));
        if ((words[1] & 0xF) != 0 || (words[3] & 8) == 0)
            throw new GxWorks3Failure("simulator_plc_stopped", "The simulated PLC is not in RUN.");
    }

    private ushort[] ReadDeviceWords(ComPtr com, ProjectId* id, string[] devices, string phase)
    {
        using (var output = new NativeOutput(devices.Length * sizeof(ushort)))
        {
            var arguments = new IntPtr[devices.Length];
            try
            {
                for (int index = 0; index < arguments.Length; index++)
                    arguments[index] = Marshal.StringToBSTR(devices[index]);
                var clock = worker.Begin();
                int code, hr;
                fixed (IntPtr* addresses = arguments)
                    hr = com.Method<ReadRandom>("ReadDeviceRandom")(com.Value, id, addresses, (uint)devices.Length, (ushort*)output.Value, out code);
                ushort[] values = null;
                if (Succeeded(hr, code))
                {
                    values = new ushort[devices.Length];
                    for (int index = 0; index < values.Length; index++) values[index] = ((ushort*)output.Value)[index];
                }
                worker.Record("ReadDeviceRandom", clock, hr, code, new { phase, devices, values });
                Require(hr, code, "ReadDeviceRandom");
                return values;
            }
            finally
            {
                foreach (IntPtr argument in arguments)
                    if (argument != IntPtr.Zero) Marshal.FreeBSTR(argument);
            }
        }
    }
}
