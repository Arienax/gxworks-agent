// Copyright 2026 Arienax
// SPDX-License-Identifier: AGPL-3.0-only
// GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

using System;
using System.Collections.Generic;
using System.Linq;
using System.Runtime.InteropServices;
using Microsoft.Win32;
using CT = System.Runtime.InteropServices.ComTypes;

internal sealed class GxWorks3TypeLibContract
{
    // The signatures are expressed in TypeLib terms. PROJECTID is a
    // one-dimensional array of 32 bytes. The native vtable returns HRESULT.
    private const string Id = "A32(UI1)";
    private const string Init = "UNKNOWN BSTR";
    private const string Action = Id + " P(I4)";
    private const string Option = Id + " I4 P(I4)";
    private static readonly Dictionary<string, Dictionary<string, string>> Methods =
        new Dictionary<string, Dictionary<string, string>>(StringComparer.Ordinal)
        {
            { "Product", new Dictionary<string, string>(StringComparer.Ordinal) {
                { "InitializeEX", Init },
                { "GetPlcSeriesList", Id + " UI2 P(UI4) P(P(ST_PRODUCT_INFO)) P(I4)" },
                { "GetPlcTypeList", Id + " UI4 UI2 P(UI4) P(P(ST_PRODUCT_INFO)) P(I4)" },
                { "GetLanguageTypeList", Id + " UI4 UI2 P(UI4) P(P(ST_PRODUCT_INFO)) P(I4)" }
            }},
            { "Project", new Dictionary<string, string>(StringComparer.Ordinal) {
                { "InitializeEX", Init },
                { "GetPlcTypeString", Id + " P(BSTR) P(I4)" },
                { "CreateNewProject", "BSTR BSTR I4 UI4 UI4 UI4 UI2 I4 " + Id + " P(I4)" },
                { "OpenProject", "BSTR UI2 I4 " + Id + " P(I4) P(I4)" },
                { "CloseProject", Option },
                { "SaveProject", Action },
                { "SaveAsProject", Id + " BSTR BSTR I4 I4 P(I4)" },
                { "ExportProjectXml", Id + " BSTR I4 P(I4) P(I4)" },
                { "ImportProjectXml", Id + " BSTR I4 I4 BSTR P(I4) P(I4)" },
                { "IsProjectCompiled", Id + " P(I4) P(I4)" },
                { "RebuildProject", Id + " I4 I4 P(UI4) P(UI4) P(UI4) P(I4)" },
                { "BuildProject", Id + " P(UI4) P(UI4) P(UI4) P(I4)" },
                { "GetPOUNames", Id + " I4 P(UI4) P(P(_ST_OBJNAME)) P(I4)" },
                { "GetPOUsLockedByBlockPassword", Id + " I4 P(UI4) P(P(_ST_OBJNAME)) P(I4)" },
                { "GetFileListForDownload", Id + " P(UI4) P(P(_ST_PLC_FILE_DATA)) P(I4)" },
                { "GetLabelDeviceComment", Id + " BSTR BSTR I4 I4 P(BSTR) P(I4)" }
            }},
            { "Session", new Dictionary<string, string>(StringComparer.Ordinal) {
                { "InitializeEX", Init }, { "IsSimulation", Id + " P(UI4) P(I4)" }
            }},
            { "View", new Dictionary<string, string>(StringComparer.Ordinal) {
                { "InitializeEX", Init }, { "StartSimulator", Option }, { "StopSimulator", Action }
            }},
            { "Communication", new Dictionary<string, string>(StringComparer.Ordinal) {
                { "InitializeEX", Init },
                { "ReadDeviceRandom", Id + " P(BSTR) UI4 P(UI2) P(I4)" },
                { "IsPlcOnline", Id + " P(I4) P(I4) P(BSTR) P(I4)" },
                { "DeviceWriteOpen", Action },
                { "DeviceWriteRun", Id + " UI4 UI4 UI4 UI4 P(UI2) P(UI2) P(UI2) P(UI2) P(UI2) P(UI2) P(UI4) P(UI8) P(I4)" },
                { "DeviceWriteClose", Action }
            }}
        };

    private readonly Dictionary<string, Dictionary<string, int>> offsets = new Dictionary<string, Dictionary<string, int>>();
    internal readonly int DownloadRecordSize;
    internal readonly int DownloadFileSizeOffset;

    private static bool IsSimulator(string operation)
    {
        return operation == "simulate_read" || operation == "simulate_scenario";
    }

    internal static bool RequiresInterface(string operation, string name)
    {
        if (operation == "check_protection") return name == "Project";
        return !IsSimulator(operation) || name != "Product";
    }

    private static Dictionary<string, string> RequiredMethods(string operation, string name, bool includeDownloadFiles)
    {
        var methods = Methods[name];
        if (operation == "check_protection")
            return new[] { "InitializeEX", "OpenProject", "GetPOUsLockedByBlockPassword", "CloseProject" }
                .ToDictionary(key => key, key => methods[key], StringComparer.Ordinal);
        if (!IsSimulator(operation))
        {
            if (name != "Project") return methods;
            return methods.Where(row => (includeDownloadFiles || row.Key != "GetFileListForDownload")
                    && ((operation != "catalog" && operation != "create") || row.Key != "GetPOUsLockedByBlockPassword")
                    && (operation == "build_and_verify" || row.Key != "BuildProject"))
                .ToDictionary(row => row.Key, row => row.Value, StringComparer.Ordinal);
        }
        if (name == "Project")
            return new[] { "InitializeEX", "OpenProject", "GetPOUsLockedByBlockPassword",
                           "IsProjectCompiled", "GetPlcTypeString", "CloseProject" }
                .ToDictionary(key => key, key => methods[key], StringComparer.Ordinal);
        if (name == "Communication" && operation == "simulate_read")
            return new[] { "InitializeEX", "ReadDeviceRandom" }
                .ToDictionary(key => key, key => methods[key], StringComparer.Ordinal);
        return methods;
    }

    private GxWorks3TypeLibContract(CT.ITypeLib library, string operation, IDictionary<string, Guid> interfaces,
                                  bool includeDownloadFiles)
    {
        if (!IsSimulator(operation) && operation != "check_protection")
            ValidateRecord(library, "ST_PRODUCT_INFO", 48, 4, "dwID:0:UI4", "wcNameStr:4:A22(UI2)");
        ValidateRecord(library, "_ST_OBJNAME", 514, 2, "wcNameStr:0:A257(UI2)");
        if (includeDownloadFiles)
        {
            var download = ValidateRecord(library, "_ST_PLC_FILE_DATA", 568, 8,
                "wFileType:0:UI2", "wcFileName:2:A257(UI2)", "lDriveNo:516:I4",
                "cFilePassword:520:A33(I1)", "ullFileSize:560:UI8");
            DownloadRecordSize = download.Size;
            DownloadFileSizeOffset = download.Offsets["ullFileSize"];
        }
        foreach (string name in Methods.Keys.Where(key => RequiresInterface(operation, key)))
        {
            Guid iid;
            if (!interfaces.TryGetValue(name, out iid)) throw Mismatch("Missing interface " + name + ".");
            offsets.Add(name, ReadMethods(library, name, iid, RequiredMethods(operation, name, includeDownloadFiles)));
        }
    }

    internal static GxWorks3TypeLibContract Load(string callDll, string operation, IDictionary<string, Guid> interfaces,
                                                bool includeDownloadFiles)
    {
        CT.ITypeLib library = null;
        try
        {
            string registered, version;
            using (var classes = RegistryKey.OpenBaseKey(RegistryHive.ClassesRoot, RegistryView.Registry32))
                library = WindowsNativeMetadata.OpenGxWorks3Library(classes, callDll, out registered, out version);
            if (library == null)
                throw Mismatch("The selected GXW3Call.dll does not match the registered x86 GXW3CallLib identity and version.");
            return new GxWorks3TypeLibContract(library, operation, interfaces, includeDownloadFiles);
        }
        catch (COMException error) { throw Mismatch(error.Message); }
        finally { if (library != null) Marshal.ReleaseComObject(library); }
    }

    internal int Offset(string name, string method)
    {
        int offset;
        Dictionary<string, int> methods;
        if (!offsets.TryGetValue(name, out methods) || !methods.TryGetValue(method, out offset))
            throw Mismatch(name + "." + method + " is outside the checked contract.");
        return offset;
    }

    private static GxWorks3Failure Mismatch(string message)
    {
        return new GxWorks3Failure("typelib_contract_mismatch", message);
    }

    private static T Read<T>(IntPtr pointer)
    {
        return (T)Marshal.PtrToStructure(pointer, typeof(T));
    }

    private static CT.TYPEATTR Attributes(CT.ITypeInfo type)
    {
        IntPtr pointer;
        type.GetTypeAttr(out pointer);
        try { return Read<CT.TYPEATTR>(pointer); }
        finally { type.ReleaseTypeAttr(pointer); }
    }

    private static string Name(CT.ITypeInfo type, int member)
    {
        string name, documentation, help;
        int context;
        type.GetDocumentation(member, out name, out documentation, out context, out help);
        return name;
    }

    private static string Describe(CT.ITypeInfo type, CT.TYPEDESC descriptor, int depth)
    {
        if (depth > 12) throw Mismatch("The TypeLib contains a recursive parameter type.");
        var tag = (VarEnum)descriptor.vt;
        if (tag == VarEnum.VT_PTR)
            return "P(" + Describe(type, Read<CT.TYPEDESC>(descriptor.lpValue), depth + 1) + ")";
        if (tag == VarEnum.VT_CARRAY)
        {
            int typeSize = Marshal.SizeOf(typeof(CT.TYPEDESC));
            // ARRAYDESC stores cDims and then the DWORD-aligned SAFEARRAYBOUND.
            if (Marshal.ReadInt16(descriptor.lpValue, typeSize) != 1 ||
                Marshal.ReadInt32(descriptor.lpValue, typeSize + 8) != 0)
                throw Mismatch("The TypeLib array must have one zero-based dimension.");
            return "A" + Marshal.ReadInt32(descriptor.lpValue, typeSize + 4) + "(" +
                Describe(type, Read<CT.TYPEDESC>(descriptor.lpValue), depth + 1) + ")";
        }
        if (tag == VarEnum.VT_USERDEFINED)
        {
            CT.ITypeInfo referenced;
            type.GetRefTypeInfo(descriptor.lpValue.ToInt32(), out referenced);
            try
            {
                IntPtr pointer;
                referenced.GetTypeAttr(out pointer);
                try
                {
                    var attrs = Read<CT.TYPEATTR>(pointer);
                    if (attrs.typekind == CT.TYPEKIND.TKIND_ALIAS)
                        return Describe(referenced, attrs.tdescAlias, depth + 1);
                    if (attrs.typekind == CT.TYPEKIND.TKIND_RECORD)
                        return Name(referenced, -1);
                    throw Mismatch("Unexpected user-defined parameter type.");
                }
                finally { referenced.ReleaseTypeAttr(pointer); }
            }
            finally { Marshal.ReleaseComObject(referenced); }
        }
        return tag.ToString().Replace("VT_", "");
    }

    private static Dictionary<string, int> ReadMethods(CT.ITypeLib library, string name, Guid iid,
        Dictionary<string, string> expected)
    {
        CT.ITypeInfo dispatch, contract = null;
        library.GetTypeInfoOfGuid(ref iid, out dispatch);
        try
        {
            var attributes = Attributes(dispatch);
            if (attributes.typekind == CT.TYPEKIND.TKIND_DISPATCH &&
                (attributes.wTypeFlags & CT.TYPEFLAGS.TYPEFLAG_FDUAL) != 0)
            {
                int reference;
                dispatch.GetRefTypeOfImplType(-1, out reference);
                dispatch.GetRefTypeInfo(reference, out contract);
            }
            var type = contract ?? dispatch;
            attributes = Attributes(type);
            if (attributes.typekind != CT.TYPEKIND.TKIND_INTERFACE || attributes.guid != iid ||
                Name(type, -1) != "IGXW3Call" + name)
                throw Mismatch("Unexpected vtable interface for " + name + ".");
            var result = new Dictionary<string, int>(StringComparer.Ordinal);
            int parameterSize = Marshal.SizeOf(typeof(CT.ELEMDESC));
            for (int index = 0; index < attributes.cFuncs; index++)
            {
                IntPtr pointer;
                type.GetFuncDesc(index, out pointer);
                try
                {
                    var function = Read<CT.FUNCDESC>(pointer);
                    string method = Name(type, function.memid), signature;
                    if (!expected.TryGetValue(method, out signature)) continue;
                    string[] parameters = signature.Split(' ');
                    int offset = function.oVft;
                    if (function.funckind != CT.FUNCKIND.FUNC_PUREVIRTUAL ||
                        function.invkind != CT.INVOKEKIND.INVOKE_FUNC ||
                        function.callconv != CT.CALLCONV.CC_STDCALL ||
                        function.elemdescFunc.tdesc.vt != (short)VarEnum.VT_HRESULT ||
                        function.cParams != parameters.Length ||
                        offset < 3 * IntPtr.Size || offset % IntPtr.Size != 0 || offset >= attributes.cbSizeVft ||
                        result.ContainsKey(method) || result.ContainsValue(offset))
                        throw Mismatch(name + "." + method + " has an unexpected method descriptor.");
                    for (int parameter = 0; parameter < parameters.Length; parameter++)
                    {
                        var element = Read<CT.ELEMDESC>(IntPtr.Add(function.lprgelemdescParam, parameter * parameterSize));
                        if (Describe(type, element.tdesc, 0) != parameters[parameter])
                            throw Mismatch(name + "." + method + " parameter " + (parameter + 1) + " differs.");
                    }
                    result.Add(method, offset);
                }
                finally { type.ReleaseFuncDesc(pointer); }
            }
            if (result.Count != expected.Count)
                throw Mismatch(name + " lacks " + String.Join(", ", expected.Keys.Except(result.Keys)) + ".");
            return result;
        }
        finally
        {
            if (contract != null) Marshal.ReleaseComObject(contract);
            Marshal.ReleaseComObject(dispatch);
        }
    }

    private sealed class Record
    {
        internal int Size;
        internal readonly Dictionary<string, int> Offsets = new Dictionary<string, int>(StringComparer.Ordinal);
    }

    private static Record ValidateRecord(CT.ITypeLib library, string name, int size, int alignment, params string[] expected)
    {
        for (int index = 0; index < library.GetTypeInfoCount(); index++)
        {
            CT.ITypeInfo type;
            library.GetTypeInfo(index, out type);
            try
            {
                if (Name(type, -1) != name) continue;
                var attributes = Attributes(type);
                if (attributes.typekind != CT.TYPEKIND.TKIND_RECORD || attributes.cbSizeInstance != size ||
                    attributes.cbAlignment != alignment || attributes.cVars != expected.Length)
                    throw Mismatch(name + " has an unexpected record layout.");
                var record = new Record { Size = attributes.cbSizeInstance };
                for (int fieldIndex = 0; fieldIndex < attributes.cVars; fieldIndex++)
                {
                    IntPtr pointer;
                    type.GetVarDesc(fieldIndex, out pointer);
                    try
                    {
                        var field = Read<CT.VARDESC>(pointer);
                        string fieldName = Name(type, field.memid);
                        string description = fieldName + ":" + field.desc.oInst + ":" + Describe(type, field.elemdescVar.tdesc, 0);
                        if (field.varkind != CT.VARKIND.VAR_PERINSTANCE || !expected.Contains(description) ||
                            record.Offsets.ContainsKey(fieldName))
                            throw Mismatch(name + "." + fieldName + " has an unexpected field layout.");
                        record.Offsets.Add(fieldName, field.desc.oInst);
                    }
                    finally { type.ReleaseVarDesc(pointer); }
                }
                return record;
            }
            finally { Marshal.ReleaseComObject(type); }
        }
        throw Mismatch("Required TypeLib record is missing: " + name + ".");
    }
}
