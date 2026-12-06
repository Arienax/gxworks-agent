// Copyright 2026 Arienax
// Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using ELEMDESC = System.Runtime.InteropServices.ComTypes.ELEMDESC;
using FUNCDESC = System.Runtime.InteropServices.ComTypes.FUNCDESC;
using IMPLTYPEFLAGS = System.Runtime.InteropServices.ComTypes.IMPLTYPEFLAGS;
using ITypeInfo = System.Runtime.InteropServices.ComTypes.ITypeInfo;
using ITypeLib = System.Runtime.InteropServices.ComTypes.ITypeLib;
using TYPEATTR = System.Runtime.InteropServices.ComTypes.TYPEATTR;
using TYPEDESC = System.Runtime.InteropServices.ComTypes.TYPEDESC;
using VARDESC = System.Runtime.InteropServices.ComTypes.VARDESC;
using TYPEKIND = System.Runtime.InteropServices.ComTypes.TYPEKIND;
using System.Text;
using Microsoft.Win32;

namespace PlcAi.NativeAdapter
{
    internal static class NativeAbiInventory
    {
        internal static readonly string[] Modules = {
            "DZDataABS_Workspace.dll", "DZDataABS_ProjectOperation.dll", "DZDataABS_CompilerAdapter.dll",
            "DZDataABS_CodeGenerator.dll", "ECCodeGeneratorFX2.dll", "ECCodeGenerator2.dll",
            "DZDataABS_Compiler_IEC.dll", "DZDataABS_Compiler.dll", "DZDataABS_SICConverter.dll",
            "DZDataABS_SICConverter_IEC.dll", "ECCompiler_IEC.dll", "DZDataABS_ProgramCheck.dll",
            "DZDataNavigatorServer.dll", "DZCommABS.dll", "DZCommABS_Inside.dll", "DZDataABS_Inside.dll"
        };

        internal static readonly string[][] Classes = {
            new[] { "navigator", "0bf65a7e-5f7d-4c34-927a-a24ef88a7c8a", "00020400-0000-0000-c000-000000000046" },
            new[] { "workspace", "97de49af-71ee-4f89-b6c3-f8bc47b6f5ad", "a5421505-a3a7-4614-8b3e-086afa94c770",
                "2a4da64f-0505-4b64-9414-e5c97594ba51", "1ef736c6-f881-4bfa-9fe4-0601bbadff23" },
            new[] { "communication", "98651bdf-9fc8-4a3e-abd3-69892b52a82c", "59313063-9d27-4f30-acb6-4e662fffa9ef",
                "a1b152dd-01e5-4764-893b-91ed0759ef35" },
            new[] { "cpu_catalog", "04b63ec6-a740-4262-a2c0-eb007d570f4a", "00020400-0000-0000-c000-000000000046",
                "f48b168e-dfdf-4a17-9006-90f020c82bd4" },
            new[] { "project_operation", "4370a267-50f0-4ce8-8fe1-2cac83f9a52c", "d4368a41-d713-4013-86f3-9ea1a3922930" },
            new[] { "compiler_adapter", "acdb206d-1d25-46aa-a3ba-a4541ba79723", "99db1d02-f474-430d-bc1f-03abf0c7064b" },
            new[] { "code_generator", "0c7c1c27-25a5-422c-b57f-7c9a57c9e7e4", "be5a1e9b-bedf-42fe-891b-46cea35f9e04" }
        };
        internal static readonly string[] ClassModules = {
            "DZDataNavigatorServer.dll", "DZDataABS_Workspace.dll", "DZCommABS.dll", "DZDataNavigatorServer.dll",
            "DZDataABS_ProjectOperation.dll", "DZDataABS_CompilerAdapter.dll", "DZDataABS_CodeGenerator.dll"
        };

        [DllImport("oleaut32", CharSet = CharSet.Unicode, PreserveSig = true)]
        internal static extern int LoadTypeLibEx(string path, int regKind, out ITypeLib library);
        [DllImport("ole32")] static extern int CoInitializeEx(IntPtr reserved, uint mode);
        [DllImport("ole32")] static extern void CoUninitialize();
        [DllImport("ole32")] static extern int CoCreateInstance(ref Guid clsid, IntPtr outer, uint context, ref Guid iid, out IntPtr instance);
        [DllImport("kernel32", CharSet = CharSet.Unicode)] static extern bool SetDllDirectory(string path);
        [DllImport("kernel32")] static extern uint SetErrorMode(uint mode);
        [DllImport("kernel32", CharSet = CharSet.Unicode, ExactSpelling = true)]
        static extern bool GetModuleHandleExW(uint flags, IntPtr address, out IntPtr handle);
        [DllImport("kernel32", CharSet = CharSet.Unicode, ExactSpelling = true)]
        static extern uint GetModuleFileNameW(IntPtr handle, StringBuilder path, int capacity);

        internal static string LoadedPath(IntPtr handle)
        {
            var path = new StringBuilder(32768);
            uint length = GetModuleFileNameW(handle, path, path.Capacity);
            return length > 0 && length < path.Capacity ? path.ToString() : null;
        }

        internal static uint AddressRva(IntPtr address)
        {
            IntPtr handle;
            if (!GetModuleHandleExW(6, address, out handle)) throw new InvalidOperationException("unmapped_native_function");
            return unchecked((uint)(address.ToInt64() - handle.ToInt64()));
        }

        internal static string AddressPath(IntPtr address)
        {
            IntPtr handle;
            return GetModuleHandleExW(6, address, out handle) ? LoadedPath(handle) : null;
        }

        internal static string RegisteredPath(Guid clsid)
        {
            using (var classes = RegistryKey.OpenBaseKey(RegistryHive.ClassesRoot, RegistryView.Registry32))
            using (var key = classes.OpenSubKey(@"CLSID\" + clsid.ToString("B") + @"\InprocServer32", false))
            {
                string value = key == null ? null : key.GetValue("") as string;
                return value == null ? null : Environment.ExpandEnvironmentVariables(value.Trim().Trim('"'));
            }
        }

        internal static string ModulePath(string root, string name)
        {
            foreach (string relative in new[] { "DNaviZero/DataAbsorber", "Easysocket/CodeGenerator", "Easysocket/Compiler",
                "DNaviZero/DZDataNavigatorServer", "DNaviZero/CommunicationAbsorber", "GPPW2", "DNaviZero", "" })
            {
                string path = Path.Combine(root, relative, name);
                if (File.Exists(path)) return Path.GetFullPath(path);
            }
            return null;
        }

        internal sealed class PortableExecutable
        {
            readonly byte[] data;
            readonly int sections, sectionCount, optional, directory;
            internal readonly ushort Machine;

            internal PortableExecutable(string path)
            {
                if (new FileInfo(path).Length > 96 * 1024 * 1024) throw new InvalidDataException("pe_inventory_size_limit");
                data = File.ReadAllBytes(path);
                int pe = checked((int)Dword(60));
                if (Word(0) != 0x5a4d || Dword(pe) != 0x4550) throw new InvalidDataException("invalid_pe_signature");
                Machine = Word(pe + 4);
                sectionCount = Word(pe + 6);
                optional = pe + 24;
                sections = optional + Word(pe + 20);
                int magic = Word(optional);
                if (magic != 0x10b && magic != 0x20b) throw new InvalidDataException("invalid_pe_optional_header");
                directory = optional + (magic == 0x10b ? 96 : 112);
            }

            internal uint ImageBase { get { return Dword(optional + 28); } }
            ushort Word(int offset) { return BitConverter.ToUInt16(data, offset); }
            uint Dword(int offset) { return BitConverter.ToUInt32(data, offset); }

            internal int Offset(uint rva)
            {
                if (rva < Dword(optional + 60)) return checked((int)rva);
                for (int index = 0; index < sectionCount; index++)
                {
                    int row = sections + index * 40;
                    uint address = Dword(row + 12), size = Dword(row + 16);
                    if (rva >= address && rva - address < size)
                        return checked((int)(Dword(row + 20) + (rva - address)));
                }
                throw new InvalidDataException("unmapped_pe_rva");
            }

            internal uint ReadRva(uint rva) { return Dword(Offset(rva)); }

            internal uint RelativeCall(uint rva)
            {
                int start = Offset(rva);
                if (data[start] != 0xe8) throw new InvalidDataException("native_anchor_call_opcode");
                return unchecked(rva + 5 + Dword(start + 1));
            }

            internal IEnumerable<uint> Instructions(string pattern, uint startRva = 0, uint endRva = UInt32.MaxValue)
            {
                string[] tokens = pattern.Split(' ');
                var bytes = Array.ConvertAll(tokens, token => token == "??" ? -1 : Convert.ToInt32(token, 16));
                for (int i = 0; i < sectionCount; i++)
                {
                    int row = sections + i * 40;
                    if ((Dword(row + 36) & 0x20000000) == 0) continue;
                    uint start = Dword(row + 12), size = Dword(row + 16);
                    int raw = checked((int)Dword(row + 20));
                    if (size < bytes.Length || endRva <= start || startRva >= start + size) continue;
                    uint first = Math.Max(start, startRva), end = Math.Min(start + size, endRva);
                    for (uint rva = first; rva + bytes.Length <= end; rva++)
                    {
                        int offset = raw + checked((int)(rva - start)), j = 0;
                        while (j < bytes.Length && (bytes[j] == -1 || data[offset + j] == bytes[j])) j++;
                        if (j == bytes.Length) yield return rva;
                    }
                }
            }

            internal bool Matches(uint rva, string pattern)
            {
                return new List<uint>(Instructions(pattern, rva, checked(rva + (uint)(pattern.Length + 1) / 3))).Count == 1;
            }

            internal HashSet<uint> Relocations()
            {
                var result = new HashSet<uint>();
                if (Dword(directory - 4) <= 5) return result;
                uint rva = Dword(directory + 40), length = Dword(directory + 44);
                for (uint index = 0; index < length;)
                {
                    if (length - index < 8) throw new InvalidDataException("native_relocation_header");
                    int at = Offset(rva + index);
                    uint page = Dword(at), block = Dword(at + 4);
                    if (block < 8 || block > length - index || (block & 1) != 0)
                        throw new InvalidDataException("native_relocation_extent");
                    for (int entry = 8; entry < block; entry += 2)
                    {
                        ushort value = Word(at + entry);
                        if ((value >> 12) == 3) result.Add(page + (uint)(value & 4095));
                    }
                    index += block;
                }
                return result;
            }

            internal string Ascii(uint rva)
            {
                int start = Offset(rva);
                int end = Array.IndexOf(data, (byte)0, start, Math.Min(4096, data.Length - start));
                if (end < 0) throw new InvalidDataException("invalid_pe_export_name");
                return Encoding.ASCII.GetString(data, start, end - start);
            }

            internal uint ImportAddressSlot(string module, string entry)
            {
                uint directoryRva = Dword(directory + 8), length = Dword(directory + 12);
                var matches = new List<uint>();
                if (directoryRva == 0) throw new InvalidDataException("native_import_directory_missing");
                for (uint delta = 0; delta + 20 <= length; delta += 20)
                {
                    int row = Offset(directoryRva + delta);
                    uint name = Dword(row + 12), lookup = Dword(row), addresses = Dword(row + 16);
                    if (name == 0) break;
                    if (!String.Equals(Ascii(name), module, StringComparison.OrdinalIgnoreCase)) continue;
                    if (lookup == 0) throw new InvalidDataException("native_import_names_missing");
                    for (uint index = 0; index < 65536; index++)
                    {
                        uint symbol = ReadRva(lookup + index * 4);
                        if (symbol == 0) break;
                        if ((symbol & 0x80000000) == 0 && Ascii(symbol + 2) == entry)
                            matches.Add(addresses + index * 4);
                    }
                }
                return PrivateAnchorResolver.Unique(matches, module + "!" + entry);
            }

            internal bool HasExports(params string[] required)
            {
                var names = new HashSet<string>(StringComparer.Ordinal);
                foreach (Export row in Exports())
                    if (row.forwarder == null && HasSectionFlags(row.rva, 0x20000000, 0))
                        foreach (string name in row.names) names.Add(name);
                return Array.TrueForAll(required, names.Contains);
            }

            internal bool HasSectionFlags(uint rva, uint required, uint excluded)
            {
                for (int i = 0; i < sectionCount; i++)
                {
                    int row = sections + i * 40;
                    uint start = Dword(row + 12), end = Math.Max(Dword(row + 8), Dword(row + 16));
                    if (rva < start || rva - start >= end) continue;
                    uint flags = Dword(row + 36);
                    return (flags & required) == required && (flags & excluded) == 0;
                }
                return false;
            }

            internal sealed class Export
            {
                public uint ordinal, rva;
                public string[] names;
                public string forwarder;
            }

            internal Export[] Exports()
            {
                uint export = Dword(directory), size = Dword(directory + 4);
                if (Dword(directory - 4) == 0 || export == 0 || size == 0) return new Export[0];
                int header = Offset(export);
                uint ordinalBase = Dword(header + 16), count = Dword(header + 20), nameCount = Dword(header + 24);
                if (count > 100000 || nameCount > 100000) throw new InvalidDataException("invalid_pe_export_count");
                int functions = Offset(Dword(header + 28));
                int names = nameCount == 0 ? 0 : Offset(Dword(header + 32));
                int ordinals = nameCount == 0 ? 0 : Offset(Dword(header + 36));
                var aliases = new Dictionary<int, List<string>>();
                for (int index = 0; index < nameCount; index++)
                {
                    int ordinal = Word(ordinals + index * 2);
                    List<string> values;
                    if (!aliases.TryGetValue(ordinal, out values)) aliases.Add(ordinal, values = new List<string>());
                    values.Add(Ascii(Dword(names + index * 4)));
                }
                var result = new List<Export>();
                for (int index = 0; index < count; index++)
                {
                    uint address = Dword(functions + index * 4);
                    if (address == 0) continue;
                    List<string> values;
                    aliases.TryGetValue(index, out values);
                    result.Add(new Export { ordinal = ordinalBase + (uint)index, names = values == null ? new string[0] : values.ToArray(),
                        rva = address, forwarder = address >= export && address - export < size ? Ascii(address) : null });
                }
                return result.ToArray();
            }
        }

        internal static string DescribeType(ITypeInfo info, TYPEDESC type, int depth)
        {
            if (depth > 16) throw new InvalidDataException("invalid_typelib_type_depth");
            var kind = (VarEnum)type.vt;
            if (kind == VarEnum.VT_PTR || kind == VarEnum.VT_SAFEARRAY)
                return kind + "(" + DescribeType(info, (TYPEDESC)Marshal.PtrToStructure(type.lpValue, typeof(TYPEDESC)), depth + 1) + ")";
            if (kind == VarEnum.VT_USERDEFINED)
            {
                ITypeInfo target;
                info.GetRefTypeInfo(unchecked((int)type.lpValue.ToInt64()), out target);
                try
                {
                    string name, ignored, help; int context;
                    target.GetDocumentation(-1, out name, out ignored, out context, out help);
                    return kind + "(" + name + ")";
                }
                finally { Marshal.ReleaseComObject(target); }
            }
            return kind.ToString();
        }

        static object DescribeTypeInfo(ITypeInfo info)
        {
            IntPtr pointer;
            info.GetTypeAttr(out pointer);
            try
            {
                var attr = (TYPEATTR)Marshal.PtrToStructure(pointer, typeof(TYPEATTR));
                string name, ignored, help; int context;
                info.GetDocumentation(-1, out name, out ignored, out context, out help);
                var methods = new List<object>();
                var fields = new List<object>();
                var implementations = new List<object>();
                for (int index = 0; index < attr.cImplTypes; index++)
                {
                    int reference;
                    info.GetRefTypeOfImplType(index, out reference);
                    ITypeInfo target;
                    info.GetRefTypeInfo(reference, out target);
                    try
                    {
                        IntPtr targetPointer;
                        target.GetTypeAttr(out targetPointer);
                        try
                        {
                            IMPLTYPEFLAGS flags;
                            info.GetImplTypeFlags(index, out flags);
                            var targetAttr = (TYPEATTR)Marshal.PtrToStructure(targetPointer, typeof(TYPEATTR));
                            implementations.Add(new { guid = targetAttr.guid, flags = flags.ToString() });
                        }
                        finally { target.ReleaseTypeAttr(targetPointer); }
                    }
                    finally { Marshal.ReleaseComObject(target); }
                }
                for (int index = 0; index < attr.cFuncs; index++)
                {
                    IntPtr method;
                    info.GetFuncDesc(index, out method);
                    try
                    {
                        var desc = (FUNCDESC)Marshal.PtrToStructure(method, typeof(FUNCDESC));
                        string methodName;
                        info.GetDocumentation(desc.memid, out methodName, out ignored, out context, out help);
                        var parameters = new List<object>();
                        int elementSize = Marshal.SizeOf(typeof(ELEMDESC));
                        for (int arg = 0; arg < desc.cParams; arg++)
                        {
                            var element = (ELEMDESC)Marshal.PtrToStructure(IntPtr.Add(desc.lprgelemdescParam, arg * elementSize), typeof(ELEMDESC));
                            parameters.Add(new { type = DescribeType(info, element.tdesc, 0), flags = element.desc.paramdesc.wParamFlags.ToString() });
                        }
                        methods.Add(new { name = methodName, memid = desc.memid, offset = (ushort)desc.oVft,
                            callconv = desc.callconv.ToString(), invoke = desc.invkind.ToString(), kind = desc.funckind.ToString(),
                            returns = DescribeType(info, desc.elemdescFunc.tdesc, 0), parameters = parameters });
                    }
                    finally { info.ReleaseFuncDesc(method); }
                }
                if (attr.typekind == TYPEKIND.TKIND_RECORD || attr.typekind == TYPEKIND.TKIND_UNION)
                {
                    for (int index = 0; index < attr.cVars; index++)
                    {
                        IntPtr address;
                        info.GetVarDesc(index, out address);
                        try
                        {
                            var variable = (VARDESC)Marshal.PtrToStructure(address, typeof(VARDESC));
                            string field;
                            info.GetDocumentation(variable.memid, out field, out ignored, out context, out help);
                            fields.Add(new { name = field, offset = variable.desc.oInst, type = DescribeType(info, variable.elemdescVar.tdesc, 0) });
                        }
                        finally { info.ReleaseVarDesc(address); }
                    }
                }
                return new { name = name, guid = attr.guid, kind = attr.typekind.ToString(), vtable_size = (ushort)attr.cbSizeVft,
                    instance_size = attr.cbSizeInstance, alignment = attr.cbAlignment, implements = implementations, methods = methods, fields = fields };
            }
            finally { info.ReleaseTypeAttr(pointer); }
        }

        static object TypeLibrary(string path)
        {
            ITypeLib library;
            int hr = LoadTypeLibEx(path, 2, out library); // REGKIND_NONE
            var types = new List<object>();
            if (hr < 0) return new { hresult = hr, types = types };
            try
            {
                for (int index = 0; index < library.GetTypeInfoCount(); index++)
                {
                    ITypeInfo info;
                    library.GetTypeInfo(index, out info);
                    try { types.Add(DescribeTypeInfo(info)); }
                    catch (COMException error) { types.Add(new { index = index, hresult = error.ErrorCode, message = error.Message }); }
                    finally { Marshal.ReleaseComObject(info); }
                }
            }
            finally { Marshal.ReleaseComObject(library); }
            return new { hresult = hr, types = types };
        }

        static object DescribeAnchors(string path, Func<PortableExecutable, Dictionary<string, uint>> resolve)
        {
            try
            {
                if (path == null) throw new FileNotFoundException("native_anchor_module_missing");
                var pe = new PortableExecutable(path);
                if (pe.Machine != 0x14c) throw new InvalidDataException("native_anchor_requires_x86");
                return new { sha256 = NativeModuleProfiles.Fingerprint(path), rvas = resolve(pe) };
            }
            catch (Exception error) { return new { error = error.Message }; }
        }

        internal static bool IsX86(string path)
        {
            if (path == null) return false;
            using (var stream = File.OpenRead(path))
            using (var header = new BinaryReader(stream))
            {
                if (stream.Length < 64 || header.ReadUInt16() != 0x5a4d) return false;
                stream.Position = 60;
                uint pe = header.ReadUInt32();
                if (pe < 64 || pe + 26L > stream.Length) return false;
                stream.Position = pe;
                if (header.ReadUInt32() != 0x4550 || header.ReadUInt16() != 0x14c) return false;
                stream.Position = pe + 24L;
                return header.ReadUInt16() == 0x10b;
            }
        }

        internal static readonly string[] ReaderExports = {
            "ObjectNew", "ObjectDelete", "Open", "Close", "ChangePToILcode", "GetStepSize"
        };
        internal static readonly string[] SfcExports = { "ChangePToSFCcode", "ChangeSFCToPcode", "ChangeSFCToPcode2" };

        internal static bool SpreadControlSupported(string path, PortableExecutable pe)
        {
            if (pe.Machine != 0x14c) return false;
            var version = FileVersionInfo.GetVersionInfo(path);
            return version.FileMajorPart == 7 && version.FileMinorPart == 0 && version.FileBuildPart == 0 &&
                version.FilePrivatePart == 52 && pe.HasExports("_SSGetData@16", "_SSGetDataLen@12");
        }

        static bool HasPublicExports(string name, PortableExecutable pe)
        {
            if (String.Equals(name, "ECCodeGeneratorFX2.dll", StringComparison.OrdinalIgnoreCase))
                return pe.HasExports(ReaderExports) && pe.HasExports(SfcExports);
            return String.Equals(name, "ECCodeGenerator2.dll", StringComparison.OrdinalIgnoreCase) && pe.HasExports(ReaderExports);
        }

        static object FileDescription(string path, bool bindings)
        {
            if (path == null || !File.Exists(path)) return null;
            var version = FileVersionInfo.GetVersionInfo(path);
            var pe = new PortableExecutable(path);
            string digest = NativeModuleProfiles.Fingerprint(path), name = Path.GetFileName(path);
            return new { path = path, file_version = version.FileVersion, product_version = version.ProductVersion,
                file_language = version.Language, machine = pe.Machine, sha256 = digest,
                architecture = pe.Machine == 0x14c ? "x86" : pe.Machine == 0x8664 ? "x64" : "unknown",
                public_profile = bindings && pe.Machine == 0x14c && NativeComContracts.HasModuleContract(path),
                export_profile = pe.Machine == 0x14c && HasPublicExports(name, pe),
                exports = bindings ? pe.Exports() : null, typelib = bindings ? TypeLibrary(path) : null };
        }

        static object InspectModule(string path, bool bindings)
        {
            try { return FileDescription(path, bindings); }
            catch (Exception error)
            {
                if (!(error is IOException || error is UnauthorizedAccessException || error is ArgumentException ||
                    error is OverflowException || error is COMException)) throw;
                return new { path = path, file_version = (string)null, sha256 = (string)null, inspection_error = error.Message };
            }
        }

        static object Activation(string root, string[] entry, string module)
        {
            Guid clsid = new Guid(entry[1]), iid = new Guid(entry[2]);
            string registered = RegisteredPath(clsid);
            IntPtr instance = IntPtr.Zero;
            bool eligible = NativeRuntimeContext.SamePath(registered, ModulePath(root, module)) && IsX86(registered);
            int hr = eligible ? CoCreateInstance(ref clsid, IntPtr.Zero, 1, ref iid, out instance) : unchecked((int)0x80040154);
            var interfaces = new List<object>();
            string[] absentOptional = new string[0];
            string loaded = null, contractError = null;
            Dictionary<string, uint> anchors = null; string anchorError = null;
            var compilerEntries = new Dictionary<int, uint>();
            var compilerFeatures = new Dictionary<string, object>();
            if (hr >= 0 && instance != IntPtr.Zero)
            {
                try
                {
                    loaded = AddressPath(Marshal.ReadIntPtr(Marshal.ReadIntPtr(instance)));
                    var bindings = new NativeComContracts();
                    try
                    {
                        if (!NativeRuntimeContext.SamePath(loaded, registered))
                            throw new InvalidOperationException("native_com_activation_module_differs: " + module);
                        bindings.Register(instance, iid, loaded, entry[0]);
                        absentOptional = bindings.AbsentTailMethods(instance, iid);
                    }
                    catch (Exception error) { contractError = error.Message; }
                    if (contractError == null && entry[0] == "compiler_adapter")
                    {
                        try
                        {
                            IntPtr table = Marshal.ReadIntPtr(instance);
                            foreach (int slot in new[] { 16, 40, 180 })
                                compilerEntries.Add(slot, AddressRva(Marshal.ReadIntPtr(table, bindings.Offset(table, slot))));
                            anchors = PrivateAnchorResolver.ResolveCompiler(new PortableExecutable(loaded), compilerEntries[40], compilerEntries[180]);
                        }
                        catch (Exception error) { anchorError = error.Message; }
                        IntPtr compilerTable = Marshal.ReadIntPtr(instance);
                        foreach (string feature in new[] { "assignments", "references", "locations" })
                        {
                            try
                            {
                                VerifyCompilerFeature(feature, loaded, slot =>
                                    AddressRva(Marshal.ReadIntPtr(compilerTable, bindings.Offset(compilerTable, slot))));
                                compilerFeatures.Add(feature, new { supported = true });
                            }
                            catch (Exception error) { compilerFeatures.Add(feature, new { supported = false, error = error.Message }); }
                        }
                    }
                    for (int index = 3; index < entry.Length; index++)
                    {
                        Guid contract = new Guid(entry[index]); IntPtr value;
                        int result = Marshal.QueryInterface(instance, ref contract, out value);
                        try
                        {
                            string owner = value == IntPtr.Zero ? null : AddressPath(Marshal.ReadIntPtr(Marshal.ReadIntPtr(value)));
                            string bindingError = null;
                            if (value != IntPtr.Zero)
                            {
                                try
                                {
                                    if (!NativeRuntimeContext.SamePath(owner, ModulePath(root, Path.GetFileName(owner))))
                                        throw new InvalidOperationException("native_com_query_module_differs");
                                    bindings.Register(value, contract, owner);
                                }
                                catch (Exception error) { bindingError = error.Message; }
                            }
                            interfaces.Add(new { iid = contract, hresult = result, loaded_path = owner, contract_error = bindingError });
                        }
                        finally { if (value != IntPtr.Zero) Marshal.Release(value); }
                    }
                }
                finally { Marshal.Release(instance); }
            }
            return new { name = entry[0], clsid = clsid, iid = iid, hresult = hr, registered_path = registered,
                activation_attempted = eligible, loaded_path = loaded, loaded_module = InspectModule(loaded, false), interfaces = interfaces,
                contract_error = contractError, optional_methods_absent = absentOptional, private_anchors = anchors, private_anchor_error = anchorError, compiler_entries = compilerEntries.ToDictionary(pair => pair.Key.ToString(), pair => pair.Value),
                compiler_features = compilerFeatures };
        }

        internal static void VerifyCompilerFeature(string feature, string path, Func<int, uint> method)
        {
            switch (feature)
            {
                case "assignments":
                    NativeComContracts.RecordSize(path, "_stDeviceAssignmentDataW");
                    PublicRecordTransport.VerifyAssignment(new PortableExecutable(path), method(56),
                        NativeComContracts.RecordSize(path, "_stRetrievalKeyW"));
                    break;
                case "references":
                    method(216);
                    PublicRecordTransport.VerifyAnalysis(new PortableExecutable(path), method(220),
                        NativeComContracts.RecordSize(path, "_stProgramAnalysisDataW"));
                    break;
                case "locations":
                    method(96);
                    method(100);
                    NativeComContracts.RecordSize(path, "_stPOURangeInformationW");
                    NativeComContracts.RecordSize(path, "_stPCodeRangeInformationW");
                    break;
                default: throw new ArgumentException("unrecognized_native_compiler_feature: " + feature);
            }
        }

        static bool InspectSpreadControl(string path)
        {
            try { return File.Exists(path) && SpreadControlSupported(path, new PortableExecutable(path)); }
            catch (IOException) { return false; }
            catch (ArgumentException) { return false; }
        }

        internal static object Inspect(string executable)
        {
            executable = Path.GetFullPath(executable);
            if (!File.Exists(executable) || !String.Equals(Path.GetFileName(executable), "GD2.exe", StringComparison.OrdinalIgnoreCase))
                throw new ArgumentException("invalid_gx_works2_executable");
            string directory = Path.GetDirectoryName(executable);
            string root = String.Equals(Path.GetFileName(directory), "GPPW2", StringComparison.OrdinalIgnoreCase)
                ? Path.GetDirectoryName(directory) : directory;
            SetErrorMode(3);
            if (!SetDllDirectory(Path.Combine(root, "DNaviZero", "DataAbsorber")))
                throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
            int hr = CoInitializeEx(IntPtr.Zero, 2);
            if (hr < 0) Marshal.ThrowExceptionForHR(hr);
            try
            {
                var modules = new Dictionary<string, object>(StringComparer.OrdinalIgnoreCase);
                foreach (string name in Modules) modules.Add(name, InspectModule(ModulePath(root, name), true));
                var activations = new List<object>();
                for (int index = 0; index < Classes.Length; index++)
                    activations.Add(Activation(root, Classes[index], ClassModules[index]));
                var liveModules = new Dictionary<string, object>(StringComparer.OrdinalIgnoreCase);
                var liveAnchors = new Dictionary<string, object>(StringComparer.OrdinalIgnoreCase);
                foreach (string name in new[] { "sc_mdi.dll", "ed_fbd.dll", "sc_edit.dll", "fpSPRU70.OCX" })
                {
                    string path = Path.Combine(directory, name);
                    liveModules.Add(name, InspectModule(path, false));
                    if (!String.Equals(name, "fpSPRU70.OCX", StringComparison.OrdinalIgnoreCase))
                        liveAnchors.Add(name, DescribeAnchors(path, pe => LiveAnchorResolver.Resolve(name, pe)));
                }
                string structured = ModulePath(root, "ECCompiler_IEC.dll");
                object envelope = DescribeAnchors(structured, pe => new Dictionary<string, uint> {
                    { "ReadStructuredEnvelope", PrivateAnchorResolver.ResolveEnvelope(pe) }
                });
                string compiler = ModulePath(root, "DZDataABS_CompilerAdapter.dll");
                object reportTransport = null;
                if (compiler != null && NativeComContracts.HasModuleContract(compiler))
                {
                    try
                    {
                        var runtime = new NativeRuntimeContext(root);
                        reportTransport = new { declared_size = NativeComContracts.RecordSize(compiler, "_stReportDataW"),
                            transfer_stride = runtime.PublicReportStride(compiler), layout_source = "typelib", transport_source = "declared_or_code" };
                    }
                    catch (Exception error) { reportTransport = new { error = error.Message }; }
                }
                var uiLanguages = new List<int>();
                foreach (string path in Directory.GetFiles(directory, "GD2_RC_*.dll"))
                {
                    int code;
                    if (Int32.TryParse(Path.GetFileNameWithoutExtension(path).Substring(7), out code)) uiLanguages.Add(code);
                }
                uiLanguages.Sort();
                return new { schema_version = 1, installation_root = root, executable = FileDescription(executable, false),
                    installed_ui_codepages = uiLanguages, modules = modules, live_modules = liveModules, com_activations = activations,
                    public_report_transport = reportTransport, live_anchors = liveAnchors,
                    spread_control_supported = InspectSpreadControl(Path.Combine(directory, "fpSPRU70.OCX")),
                    structured_envelope = envelope };
            }
            finally { CoUninitialize(); }
        }
    }
}
