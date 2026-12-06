// Copyright 2026 Arienax
// Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Web.Script.Serialization;
using Pe = PlcAi.NativeAdapter.NativeAbiInventory.PortableExecutable;

namespace PlcAi.NativeAdapter
{
    internal sealed class NativeRuntimeContext
    {
        [DllImport("kernel32", CharSet = CharSet.Unicode)] static extern IntPtr GetModuleHandle(string name);
        readonly Dictionary<string, string> fingerprints = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        readonly string root;
        // Scoped to the isolated adapter process, like the existing fingerprints.
        readonly Dictionary<string, Pe> parsedImages = new Dictionary<string, Pe>(StringComparer.OrdinalIgnoreCase);
        Pe reportLoopImage;
        uint[] reportLoopSites;
        Dictionary<string, uint> privateAddresses;
        Dictionary<string, string> authorizedModules;
        internal string PrivateBindingError { get; private set; }
        internal bool IsVerificationRun { get { return Environment.GetEnvironmentVariable("GX_NATIVE_ABI_VERIFY") == "1"; } }
        internal string PrivateBindingKind { get { return IsVerificationRun ? "isolated-verification" : "verified-local-anchors"; } }
        internal readonly string Version;

        internal NativeRuntimeContext(string directory)
        {
            root = Path.GetFullPath(directory);
            string executable = Path.Combine(root, "GPPW2", "GD2.exe");
            if (!File.Exists(executable)) executable = Path.Combine(root, "GD2.exe");
            if (!File.Exists(executable)) throw new InvalidOperationException("native_installation_missing_gd2");
            var info = FileVersionInfo.GetVersionInfo(executable);
            Version = String.Format("{0}.{1}.{2}.{3}", info.FileMajorPart, info.FileMinorPart, info.FileBuildPart, info.FilePrivatePart);
        }

        internal string Fingerprint(string path)
        {
            string value;
            if (!fingerprints.TryGetValue(path, out value))
                fingerprints.Add(path, value = NativeModuleProfiles.Fingerprint(path));
            return value;
        }

        internal Pe ExecutableImage(string path)
        {
            path = Path.GetFullPath(path);
            Pe image;
            if (!parsedImages.TryGetValue(path, out image))
                parsedImages.Add(path, image = new Pe(path));
            return image;
        }

        uint[] ReportLoopSites(Pe image)
        {
            if (reportLoopImage != image)
            {
                reportLoopSites = PrivateAnchorResolver.ReportLoopSites(image);
                reportLoopImage = image;
            }
            return reportLoopSites;
        }

        internal static bool SamePath(string actual, string expected)
        {
            return actual != null && expected != null &&
                String.Equals(Path.GetFullPath(actual), Path.GetFullPath(expected), StringComparison.OrdinalIgnoreCase);
        }

        internal void VerifyRegistration(Guid clsid, string module)
        {
            string actual = NativeAbiInventory.RegisteredPath(clsid);
            string expected = NativeAbiInventory.ModulePath(root, module);
            if (!SamePath(actual, expected) || !NativeAbiInventory.IsX86(actual))
                throw new InvalidOperationException("unverified_native_com_registration: " + module);
        }

        internal string VerifyInterface(IntPtr value)
        {
            if (value == IntPtr.Zero) throw new InvalidOperationException("null_native_interface");
            string path = NativeAbiInventory.AddressPath(Marshal.ReadIntPtr(Marshal.ReadIntPtr(value)));
            string name = Path.GetFileName(path);
            if (name == null || !SamePath(path, NativeAbiInventory.ModulePath(root, name)) ||
                    !NativeAbiInventory.IsX86(path))
                throw new InvalidOperationException("unverified_native_com_module: " + name);
            return path;
        }

        static readonly string[] IecModules = {
            "DZDataABS_Workspace.dll", "DZDataABS_CompilerAdapter.dll", "DZDataABS_Compiler_IEC.dll",
            "DZDataABS_SICConverter_IEC.dll", "ECCompiler_IEC.dll"
        };
        static readonly string[] SfcModules = {
            "DZDataABS_Workspace.dll", "DZDataABS_CompilerAdapter.dll", "DZDataABS_Compiler.dll", "DZDataABS_SICConverter.dll"
        };

        internal bool TryBindAdvancedDiagnostics(IntPtr compiler, NativeComContracts contracts, bool sfc)
        {
            privateAddresses = null;
            authorizedModules = null;
            PrivateBindingError = null;
            try
            {
                var modules = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
                foreach (string module in sfc ? SfcModules : IecModules)
                {
                    string selected = NativeAbiInventory.ModulePath(root, module);
                    if (!NativeAbiInventory.IsX86(selected))
                        throw new InvalidOperationException("unresolved_native_private_module: " + module);
                    modules.Add(module, Fingerprint(selected));
                }
                string adapter = NativeAbiInventory.ModulePath(root, "DZDataABS_CompilerAdapter.dll");
                IntPtr table = Marshal.ReadIntPtr(compiler);
                uint progress = NativeAbiInventory.AddressRva(Marshal.ReadIntPtr(table, contracts.Offset(table, 40)));
                uint check = NativeAbiInventory.AddressRva(Marshal.ReadIntPtr(table, contracts.Offset(table, 180)));
                var compilerImage = ExecutableImage(adapter);
                var rvas = PrivateAnchorResolver.ResolveCompiler(compilerImage, progress, check, ReportLoopSites(compilerImage));
                if (!sfc)
                {
                    string envelope = NativeAbiInventory.ModulePath(root, "ECCompiler_IEC.dll");
                    rvas.Add("ReadStructuredEnvelope", PrivateAnchorResolver.ResolveEnvelope(ExecutableImage(envelope)));
                }
                if (!IsVerificationRun) VerifyReceipt(modules, rvas, sfc);
                privateAddresses = rvas;
                authorizedModules = modules;
                return true;
            }
            catch (Exception error)
            {
                PrivateBindingError = error.Message;
                return false;
            }
        }

        void VerifyReceipt(Dictionary<string, string> modules, Dictionary<string, uint> rvas, bool sfc)
        {
            string encrypted = Environment.GetEnvironmentVariable(sfc ? "GX_NATIVE_ABI_SFC_RECEIPT" : "GX_NATIVE_ABI_RECEIPT");
            if (String.IsNullOrEmpty(encrypted))
                throw new InvalidOperationException("native_private_verification_missing");
            byte[] clear = ProtectedData.Unprotect(Convert.FromBase64String(encrypted),
                Encoding.UTF8.GetBytes("gxworks2-native-abi/v2"), DataProtectionScope.CurrentUser);
            var receipt = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(Encoding.UTF8.GetString(clear));
            var fingerprints = receipt["modules"] as Dictionary<string, object>;
            var targets = receipt["rvas"] as Dictionary<string, object>;
            var checks = receipt["checks"] as Dictionary<string, object>;
            string[] required = sfc
                ? new[] { "compile", "public_check", "owned_check_input" }
                : new[] { "compile", "public_check", "public_100_byte_transport", "raw_report_cleanup",
                    "raw_report_conversion", "owned_check_input", "raw_check", "negative_compile" };
            if (Convert.ToInt32(receipt["schema_version"]) != 2 ||
                !SamePath(receipt["installation"] as string, root) ||
                checks == null || required.Any(name => !checks.ContainsKey(name) || !true.Equals(checks[name])) ||
                fingerprints == null || targets == null ||
                fingerprints.Count != modules.Count || targets.Count != rvas.Count ||
                modules.Any(x => !fingerprints.ContainsKey(x.Key) || !x.Value.Equals(fingerprints[x.Key])) ||
                rvas.Any(x => !targets.ContainsKey(x.Key) || Convert.ToUInt32(targets[x.Key]) != x.Value))
                throw new InvalidOperationException("native_private_verification_differs");
        }

        internal uint PrivateRva(PrivateFunction function)
        {
            uint value;
            if (privateAddresses == null || !privateAddresses.TryGetValue(function.ToString(), out value))
                throw new InvalidOperationException("unresolved_native_private_anchor: " + function);
            return value;
        }

        internal int PublicReportStride(string path)
        {
            string name = Path.GetFileName(path);
            int declared = NativeComContracts.RecordSize(path, "_stReportDataW");
            if (!String.Equals(name, "DZDataABS_CompilerAdapter.dll", StringComparison.OrdinalIgnoreCase) ||
                !NativeAbiInventory.IsX86(path))
                throw new InvalidOperationException("unresolved_native_public_report_transport");
            NativeComContracts.RecordSize(path, "_stReportArgumentListsW");
            NativeComContracts.RecordSize(path, "stObjID");
            if (declared == 100) return declared;
            Pe image = ExecutableImage(path);
            return PrivateAnchorResolver.PublicReportStride(image, ReportLoopSites(image));
        }

        internal IntPtr RequirePrivateModule(string name, string folder, out string path)
        {
            IntPtr module = GetModuleHandle(name);
            path = module == IntPtr.Zero ? null : NativeAbiInventory.LoadedPath(module);
            string digest;
            if (!SamePath(path, Path.Combine(root, folder, name)) || authorizedModules == null ||
                !authorizedModules.TryGetValue(name, out digest) || digest != Fingerprint(path))
                throw new InvalidOperationException("unresolved_native_private_module: " + name);
            return module;
        }

        internal IntPtr RequireExportModule(string name, string folder, out string path, params string[] required)
        {
            IntPtr module = GetModuleHandle(name);
            path = module == IntPtr.Zero ? null : NativeAbiInventory.LoadedPath(module);
            if (!SamePath(path, Path.Combine(root, folder, name)) || !NativeAbiInventory.IsX86(path) ||
                !ExecutableImage(path).HasExports(required))
                throw new InvalidOperationException("unresolved_native_exports: " + name);
            return module;
        }

    }

    internal static class ComMethodBinding
    {
        internal static T Resolve<T>(IntPtr instance, int offset)
        {
            var address = Marshal.ReadIntPtr(Marshal.ReadIntPtr(instance), offset);
            return (T)(object)Marshal.GetDelegateForFunctionPointer(address, typeof(T));
        }
    }

    internal static class ExportFunctionBinding
    {
        [DllImport("kernel32", CharSet = CharSet.Ansi, ExactSpelling = true)]
        static extern IntPtr GetProcAddress(IntPtr module, string name);

        internal static T Resolve<T>(IntPtr module, string name) where T : class
        {
            IntPtr address = GetProcAddress(module, name);
            if (address == IntPtr.Zero || !NativeRuntimeContext.SamePath(NativeAbiInventory.AddressPath(address), NativeAbiInventory.LoadedPath(module)))
                throw new InvalidOperationException("unresolved_native_export: " + name);
            return Marshal.GetDelegateForFunctionPointer(address, typeof(T)) as T;
        }
    }

    internal enum PrivateFunction
    {
        CompilerContext, SelectCompilerAdapter, ReleaseRawReports, ConvertPublicReport, ReadStructuredEnvelope
    }

    internal static class PrivateFunctionBinding
    {
        internal static T Resolve<T>(NativeRuntimeContext runtime, PrivateFunction function) where T : class
        {
            string module = "DZDataABS_CompilerAdapter.dll", folder = "DNaviZero/DataAbsorber";
            if (function == PrivateFunction.ReadStructuredEnvelope)
            {
                module = "ECCompiler_IEC.dll";
                folder = "Easysocket/Compiler";
            }
            uint offset = runtime.PrivateRva(function);
            string path;
            IntPtr owner = runtime.RequirePrivateModule(module, folder, out path);
            return Marshal.GetDelegateForFunctionPointer(IntPtr.Add(owner, checked((int)offset)), typeof(T)) as T;
        }
    }
}
