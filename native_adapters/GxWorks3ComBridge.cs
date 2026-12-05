// Copyright 2026 Arienax
// Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using Microsoft.Win32;

internal sealed unsafe class GxWorks3ComBridge
{
    private const ushort CallTimeout = 30;
    private const int Hidden = 2;
    internal const int PartialXml = 0x1901;
    private const int AlreadySimulating = 0x1026;

    [StructLayout(LayoutKind.Sequential, Pack = 1)]
    private struct ProjectId { public fixed byte Bytes[32]; }
    [StructLayout(LayoutKind.Sequential, Pack = 1)]
    private struct MenuRow { public uint Id; public fixed char Name[22]; }
    [StructLayout(LayoutKind.Sequential, Pack = 1)]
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
    private delegate int GetText(IntPtr self, ProjectId* id, out IntPtr value, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int Rebuild(IntPtr self, ProjectId* id, int labelAssignmentType, int checkProgram, out uint errors, out uint warnings, out uint checkWarnings, out int code);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate int GetNames(IntPtr self, ProjectId* id, int filter, out uint count, out IntPtr rows, out int code);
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

    private static readonly Interface Product = new Interface("Product", "8da501e2-a5c2-48f5-9e18-b396fe88c5dc", "7ad9a457-0428-4b0d-9bb0-7dd3267821f6", 14);
    private static readonly Interface Project = new Interface("Project", "b8fb0f14-3102-4c45-bc50-ddd931402475", "e08d3c60-12e5-4f3c-9a79-315cfbfe3389", 23);
    private static readonly Interface Session = new Interface("Session", "6896a2ff-5f4e-4540-a167-00e220c5a521", "7ecae380-ec16-4562-a71b-3046455b5a7c", 14);
    private static readonly Interface View = new Interface("View", "9b637eca-ad0c-44a8-a8dc-8d84aa631894", "8bc7e5ad-7b5d-443d-8bd7-08a098327080", 8);
    private static readonly Interface Communication = new Interface("Communication", "59f35404-36d9-4291-92de-1e8f5f540f13", "69f228f8-5ec3-4dc6-b870-63dc1a258aee", 45);
    internal static readonly Regex DeviceAddress = new Regex(@"\A(?:K4(?:SM|M|Y)|[A-Za-z]{1,6})[0-9A-Fa-f]{1,8}\z", RegexOptions.CultureInvariant);
    internal static readonly Regex CommentAddress = new Regex(@"\A[A-Za-z]{1,6}[0-9A-Fa-f]{1,8}(\.[0-9A-Fa-f])?\z", RegexOptions.CultureInvariant);

    private readonly GxWorks3Adapter worker;
    private readonly string callDll;

    internal GxWorks3ComBridge(GxWorks3Adapter worker, string callDll)
    {
        this.worker = worker;
        this.callDll = callDll;
    }

    private sealed class Interface
    {
        internal readonly string Name;
        internal readonly Guid ClassId, InterfaceId;
        internal readonly int InitializeSlot;

        internal Interface(string name, string clsid, string iid, int slot)
        {
            Name = name;
            ClassId = new Guid(clsid);
            InterfaceId = new Guid(iid);
            InitializeSlot = slot;
        }
    }

    private sealed class ComPtr : IDisposable
    {
        internal readonly IntPtr Value;
        internal ComPtr(IntPtr value) { Value = value; }
        internal T Method<T>(int slot) where T : class
        {
            IntPtr method = Marshal.ReadIntPtr(Marshal.ReadIntPtr(Value), slot * IntPtr.Size);
            return (T)(object)Marshal.GetDelegateForFunctionPointer(method, typeof(T));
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

    private ComPtr Activate(Interface contract)
    {
        Guid clsid = contract.ClassId, iid = contract.InterfaceId;
        using (RegistryKey classes = RegistryKey.OpenBaseKey(RegistryHive.ClassesRoot, RegistryView.Registry32))
        using (RegistryKey server = classes.OpenSubKey(@"CLSID\" + clsid.ToString("B") + @"\InprocServer32"))
        {
            string registered = server == null ? null : server.GetValue(null) as string;
            if (String.IsNullOrWhiteSpace(registered) ||
                !String.Equals(Path.GetFullPath(registered.Trim().Trim('"')), callDll, StringComparison.OrdinalIgnoreCase))
                throw new GxWorks3Failure("com_installation_mismatch", "The x86 COM registration does not select the requested GXW3Call.dll.");
        }
        var clock = worker.Begin();
        IntPtr instance;
        int hr = CoCreateInstance(ref clsid, IntPtr.Zero, 1, ref iid, out instance);
        worker.Record(contract.Name + ".CoCreateInstance", clock, hr, null, null);
        Marshal.ThrowExceptionForHR(hr);
        var com = new ComPtr(instance);
        try
        {
            using (var culture = new TextArgument("en-US"))
            {
                clock = worker.Begin();
                hr = com.Method<Initialize>(contract.InitializeSlot)(com.Value, IntPtr.Zero, culture.Value);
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
                int hr = com.Method<ListSeries>(9)(com.Value, id, CallTimeout, out count, out rows, out code);
                var series = CopyMenu(hr, code, count, rows);
                worker.Record("GetPlcSeriesList", clock, hr, code, new { count, items = series });
                Require(hr, code, "GetPlcSeriesList");
                if (series.Length == 0)
                    throw new GxWorks3Failure("invalid_catalog", "No GX Works3 series were returned.");
                foreach (MenuItem entry in series)
                    ReadMenu(com, id, 10, "GetPlcTypeList", entry.id);
            }
            foreach (uint cpu in languageCpus)
                ReadMenu(com, id, 11, "GetLanguageTypeList", cpu);
        }
    }

    private void ReadMenu(ComPtr com, ProjectId* id, int slot, string method, uint key)
    {
        var clock = worker.Begin();
        uint count;
        IntPtr rows;
        int code;
        int hr = com.Method<ListMenu>(slot)(com.Value, id, key, CallTimeout, out count, out rows, out code);
        var items = CopyMenu(hr, code, count, rows);
        worker.Record(method, clock, hr, code, new { key, count, items });
        Require(hr, code, method);
        if (count != items.Length)
            throw new GxWorks3Failure("invalid_catalog", method + " returned an invalid table.");
    }

    internal void RunProject(GxWorks3Request request)
    {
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
                    hr = com.Method<Create>(9)(com.Value, path.Value, title.Value, 0, request.series,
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

                int readOnly = 0;
                hr = com.Method<Open>(10)(com.Value, path.Value, CallTimeout, Hidden, id, ref readOnly, out code);
                opened = Succeeded(hr, code);
                worker.Record("OpenProject", clock, hr, code, new { path = request.project_path, read_only = readOnly != 0, user_interface_mode = Hidden });
                Require(hr, code, "OpenProject");

                bool compiled = IsCompiled(com, id, "open");
                string cpu = ReadCpu(com, id);
                if (cpu.StartsWith("RJ72GF15-T2", StringComparison.OrdinalIgnoreCase))
                    throw new GxWorks3Failure("parameter_only_target", "This target only supports parameter operations.");

                switch (request.operation)
                {
                    case "compile_and_verify":
                        RebuildAndSave(com, id, request, title);
                        break;
                    case "inspect_cold":
                        ReadPous(com, id);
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
                        if (request.expected_cpu != null && !String.Equals(cpu, request.expected_cpu, StringComparison.OrdinalIgnoreCase))
                            throw new GxWorks3Failure("simulator_cpu_mismatch", "The opened CPU did not match the sampling request.");
                        if (!compiled)
                            throw new GxWorks3Failure("uncompiled_project", "Simulator3 requires a compiled project.");
                        Simulate(id, request.devices);
                        break;
                }
            }
            finally
            {
                if (opened || HasProjectId(id))
                {
                    var clock = Stopwatch.StartNew();
                    int code;
                    int hr = com.Method<ProjectOption>(11)(com.Value, id, 0, out code);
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
        int hr = com.Method<GetFlag>(38)(com.Value, id, out raw, out code);
        worker.Record("IsProjectCompiled", clock, hr, code, new { phase, compiled = Succeeded(hr, code) ? (bool?)(raw != 0) : null });
        Require(hr, code, "IsProjectCompiled");
        return raw != 0;
    }

    private string ReadCpu(ComPtr com, ProjectId* id)
    {
        var clock = worker.Begin();
        IntPtr text;
        int code;
        int hr = com.Method<GetText>(8)(com.Value, id, out text, out code);
        string name;
        try { name = text == IntPtr.Zero ? null : Marshal.PtrToStringBSTR(text); }
        finally { if (text != IntPtr.Zero) Marshal.FreeBSTR(text); }
        worker.Record("GetPlcTypeString", clock, hr, code, new { name });
        Require(hr, code, "GetPlcTypeString");
        if (String.IsNullOrWhiteSpace(name))
            throw new GxWorks3Failure("missing_cpu", "The project did not return its CPU name.");
        return name;
    }

    private void ReadPous(ComPtr com, ProjectId* id)
    {
        const int filter = 0;
        var clock = worker.Begin();
        uint count;
        IntPtr rows;
        int code;
        int hr = com.Method<GetNames>(60)(com.Value, id, filter, out count, out rows, out code);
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

    private void RebuildAndSave(ComPtr com, ProjectId* id, GxWorks3Request request, TextArgument title)
    {
        const int assignment = 2, saveType = 0;
        int check = (request.check_program ?? true) ? 1 : 0;
        var clock = worker.Begin();
        uint errors, warnings, checkWarnings;
        int code;
        int hr = com.Method<Rebuild>(41)(com.Value, id, assignment, check, out errors, out warnings, out checkWarnings, out code);
        worker.Record("RebuildProject", clock, hr, code, new { errors, warnings, checkWarnings, label_assignment_type = assignment, check_program = check });
        bool compiled = IsCompiled(com, id, "after_rebuild");
        Require(hr, code, "RebuildProject");
        if (errors != 0 || !compiled)
            throw new GxWorks3Failure("compile_failed", "The project did not compile successfully.");
        ReadPous(com, id);
        using (var path = new TextArgument(request.save_path))
        {
            clock = worker.Begin();
            hr = com.Method<SaveAs>(14)(com.Value, id, path.Value, title.Value, saveType, 0, out code);
            worker.Record("SaveAsProject", clock, hr, code, new { path = request.save_path, save_type = saveType });
            Require(hr, code, "SaveAsProject");
        }
        ExportIfRequested(com, id, request.xml_path);
    }

    private void ExportIfRequested(ComPtr com, ProjectId* id, string xmlPath)
    {
        if (xmlPath == null) return;
        using (var path = new TextArgument(xmlPath))
        {
            var clock = worker.Begin();
            int errors, code;
            int hr = com.Method<Export>(24)(com.Value, id, path.Value, 0, out errors, out code);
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
            int hr = com.Method<GetDeviceComment>(86)(com.Value, id, name.Value, owner.Value,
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
            int hr = com.Method<ImportXml>(26)(com.Value, id, path.Value, importFlags, importMode,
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
        int hr = com.Method<ProjectAction>(13)(com.Value, id, out code);
        worker.Record("SaveProject", clock, hr, code, new { path = projectPath });
        Require(hr, code, "SaveProject");
    }

    private void Simulate(ProjectId* id, string[] devices)
    {
        using (var view = Activate(View))
        using (var session = Activate(Session))
        {
            var clock = worker.Begin();
            int code;
            bool ownsSimulator = false;
            try
            {
                int hr = view.Method<ProjectOption>(29)(view.Value, id, 0, out code);
                worker.Record("StartSimulator", clock, hr, code, new { already_running = hr >= 0 && code == AlreadySimulating });
                if (hr >= 0 && code == AlreadySimulating)
                    throw new GxWorks3Failure("simulator_already_running", "Simulator3 already has a session.");
                Require(hr, code, "StartSimulator");
                ownsSimulator = true;

                clock = worker.Begin();
                int raw;
                hr = session.Method<GetFlag>(11)(session.Value, id, out raw, out code);
                worker.Record("IsSimulation", clock, hr, code, new { active = Succeeded(hr, code) && raw != 0 });
                Require(hr, code, "IsSimulation");
                if (raw == 0)
                    throw new GxWorks3Failure("simulation_inactive", "The project did not enter Simulator3.");
                SampleDevices(id, devices);
            }
            finally
            {
                if (ownsSimulator)
                {
                    clock = Stopwatch.StartNew();
                    int hr = view.Method<ProjectAction>(30)(view.Value, id, out code);
                    worker.Record("StopSimulator", clock, hr, code, null);
                }
            }
        }
    }

    private void SampleDevices(ProjectId* id, string[] devices)
    {
        using (var com = Activate(Communication))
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
                    hr = com.Method<ReadRandom>(23)(com.Value, id, addresses, (uint)devices.Length, (ushort*)output.Value, out code);
                ushort[] values = null;
                if (Succeeded(hr, code))
                {
                    values = new ushort[devices.Length];
                    for (int index = 0; index < values.Length; index++) values[index] = ((ushort*)output.Value)[index];
                }
                worker.Record("ReadDeviceRandom", clock, hr, code, new { devices, values });
                Require(hr, code, "ReadDeviceRandom");
            }
            finally
            {
                foreach (IntPtr argument in arguments)
                    if (argument != IntPtr.Zero) Marshal.FreeBSTR(argument);
            }
        }
    }
}
