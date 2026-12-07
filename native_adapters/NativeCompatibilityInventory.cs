// Copyright 2026 Arienax
// Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using System.Web.Script.Serialization;
using Microsoft.Win32;
using PlcAi.NativeAdapter;

internal static class NativeCompatibilityInventory
{
    private static object FileDetails(string path)
    {
        if (!File.Exists(path)) return null;
        var version = FileVersionInfo.GetVersionInfo(path);
        return new { path = path, architecture = WindowsNativeMetadata.Architecture(path),
            file_version = version.FileVersion, product_version = version.ProductVersion, language = version.Language,
            sha256 = NativeModuleProfiles.Fingerprint(path), signature = WindowsNativeMetadata.VerifySignature(path) };
    }

    private static object MxControl(string progId, RegistryView view)
    {
        string architecture = view == RegistryView.Registry32 ? "x86" : "x64";
        using (var classes = RegistryKey.OpenBaseKey(RegistryHive.ClassesRoot, view))
        using (var key = classes.OpenSubKey(progId + @"\CLSID"))
        {
            Guid clsid = Guid.Empty;
            bool registered = key != null && Guid.TryParse(key.GetValue(null) as string, out clsid);
            string server = registered ? WindowsNativeMetadata.RegisteredServer(classes, clsid) : null;
            bool available = File.Exists(server) && WindowsNativeMetadata.Architecture(server) == architecture;
            return new { prog_id = progId, architecture = architecture, registered = registered,
                registered_path = server, available = available };
        }
    }

    private static object GxWorks3TypeLib(string callDll)
    {
        using (var classes = RegistryKey.OpenBaseKey(RegistryHive.ClassesRoot, RegistryView.Registry32))
        {
            string registered = WindowsNativeMetadata.RegisteredGxWorks3Library(classes);
            var com = new Dictionary<string, object>();
            bool matching = true;
            foreach (var clsid in new[] { WindowsNativeMetadata.ProductClass, WindowsNativeMetadata.ProjectClass,
                WindowsNativeMetadata.SessionClass, WindowsNativeMetadata.ViewClass, WindowsNativeMetadata.CommunicationClass })
            {
                string server = WindowsNativeMetadata.RegisteredServer(classes, new Guid(clsid));
                bool same = WindowsNativeMetadata.IsSamePath(server, callDll);
                matching &= same;
                com.Add(clsid, new { registered_path = server, path_matches = same });
            }
            bool typelibPathMatches = WindowsNativeMetadata.IsSamePath(registered, callDll);
            bool readable = false;
            ITypeLib library = null;
            try
            {
                if (typelibPathMatches && File.Exists(callDll))
                {
                    library = WindowsNativeMetadata.LoadLibrary(callDll);
                    readable = WindowsNativeMetadata.IsGxWorks3Library(WindowsNativeMetadata.LibraryAttributes(library));
                }
            }
            catch (COMException) { }
            finally { if (library != null) Marshal.ReleaseComObject(library); }
            return new { libid = WindowsNativeMetadata.GxWorks3Library, version = "1.0", registered_path = registered,
                path_matches = typelibPathMatches, readable = readable, com_classes = com,
                available = matching && readable && WindowsNativeMetadata.Architecture(callDll) == "x86" };
        }
    }

    private static object Inspect(string executable, bool gx3)
    {
        string path = Path.GetFullPath(executable);
        string fileName = gx3 ? "GXW3.exe" : "GD2.exe";
        if (!String.Equals(Path.GetFileName(path), fileName, StringComparison.OrdinalIgnoreCase))
            throw new ArgumentException("Expected " + fileName);
        string directory = Path.GetDirectoryName(path);
        string standard = gx3 ? "GPPW3" : "GPPW2";
        string root = String.Equals(Path.GetFileName(directory), standard, StringComparison.OrdinalIgnoreCase)
            ? Path.GetDirectoryName(directory) : directory;
        string callDll = gx3 ? Path.Combine(directory, "GXW3Call.dll") : null;
        var codepages = new SortedSet<int>();
        if (!gx3 && Directory.Exists(directory))
        {
            foreach (string resource in Directory.EnumerateFiles(directory, "GD2_RC_*.dll"))
            {
                int codepage;
                if (Int32.TryParse(Path.GetFileNameWithoutExtension(resource).Substring("GD2_RC_".Length), out codepage))
                    codepages.Add(codepage);
            }
        }
        return new { status = File.Exists(path) ? "inspected" : "unavailable", installation_root = root,
            runtime_directory = directory, standard_runtime_directory = Directory.Exists(Path.Combine(root, standard)),
            executable = FileDetails(path), call_dll = gx3 ? FileDetails(callDll) : null,
            installed_ui_codepages = codepages.ToArray(), typelib = gx3 ? GxWorks3TypeLib(callDll) : null };
    }

    [STAThread]
    internal static int Main(string[] args)
    {
        try
        {
            object gx2 = null, gx3 = null;
            for (int index = 0; index < args.Length; index += 2)
            {
                if (index + 1 == args.Length) throw new ArgumentException("Expected an executable path.");
                if (args[index] == "--inspect-gxworks2" && gx2 == null) gx2 = Inspect(args[index + 1], false);
                else if (args[index] == "--inspect-gxworks3" && gx3 == null) gx3 = Inspect(args[index + 1], true);
                else throw new ArgumentException("Unknown or repeated inspection option.");
            }
            var mx = new[] { MxControl("ActProgType.ActProgType", RegistryView.Registry32),
                MxControl("ActProgType64.ActProgType64", RegistryView.Registry64),
                MxControl("ActUtlType.ActUtlType", RegistryView.Registry32),
                MxControl("ActUtlType64.ActUtlType64", RegistryView.Registry64) };
            Console.OutputEncoding = new System.Text.UTF8Encoding(false);
            Console.WriteLine(new JavaScriptSerializer().Serialize(new { schema_version = 2, gxworks2 = gx2, gxworks3 = gx3, mx_component = mx }));
            return 0;
        }
        catch (Exception error)
        {
            Console.Error.WriteLine(error.Message);
            return 1;
        }
    }
}
