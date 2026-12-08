// Copyright 2026 Arienax
// Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using System.Security.Cryptography;
using System.Security.Cryptography.X509Certificates;
using Microsoft.Win32;
using TYPELIBATTR = System.Runtime.InteropServices.ComTypes.TYPELIBATTR;
using SYSKIND = System.Runtime.InteropServices.ComTypes.SYSKIND;

internal static class WindowsNativeMetadata
{
    internal static readonly Guid GxWorks3Library = new Guid("B315BAD7-5F04-4D1B-9689-EA2F41BC5BF4");
    internal const string ProductClass = "8da501e2-a5c2-48f5-9e18-b396fe88c5dc";
    internal const string ProjectClass = "b8fb0f14-3102-4c45-bc50-ddd931402475";
    internal const string SessionClass = "6896a2ff-5f4e-4540-a167-00e220c5a521";
    internal const string ViewClass = "9b637eca-ad0c-44a8-a8dc-8d84aa631894";
    internal const string CommunicationClass = "59f35404-36d9-4291-92de-1e8f5f540f13";

    [DllImport("oleaut32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern int LoadTypeLibEx(string path, int kind, out ITypeLib library);

    internal static ITypeLib LoadLibrary(string path)
    {
        ITypeLib library;
        Marshal.ThrowExceptionForHR(LoadTypeLibEx(path, 2, out library)); // REGKIND_NONE
        return library;
    }

    internal static TYPELIBATTR LibraryAttributes(ITypeLib library)
    {
        IntPtr pointer;
        library.GetLibAttr(out pointer);
        try { return (TYPELIBATTR)Marshal.PtrToStructure(pointer, typeof(TYPELIBATTR)); }
        finally { library.ReleaseTLibAttr(pointer); }
    }

    internal static bool IsGxWorks3Library(TYPELIBATTR attributes)
    {
        return attributes.guid == GxWorks3Library && attributes.wMajorVerNum == 1 &&
            attributes.wMinorVerNum == 0 && attributes.syskind == SYSKIND.SYS_WIN32;
    }

    internal static string RegisteredPath(RegistryKey root, string subkey)
    {
        using (RegistryKey key = root.OpenSubKey(subkey))
        {
            string value = key == null ? null : key.GetValue(null) as string;
            if (String.IsNullOrWhiteSpace(value)) return null;
            try
            {
                string path = value.Trim().Trim('"');
                return Path.IsPathRooted(path) ? Path.GetFullPath(path) : null;
            }
            catch (ArgumentException) { return null; }
            catch (NotSupportedException) { return null; }
            catch (PathTooLongException) { return null; }
        }
    }

    internal static string RegisteredServer(RegistryKey root, Guid clsid)
    {
        return RegisteredPath(root, @"CLSID\" + clsid.ToString("B") + @"\InprocServer32");
    }

    internal static string RegisteredGxWorks3Library(RegistryKey root)
    {
        return RegisteredPath(root, @"TypeLib\" + GxWorks3Library.ToString("B") + @"\1.0\0\win32");
    }

    internal static bool IsSamePath(string registered, string selected)
    {
        return registered != null && String.Equals(registered, selected, StringComparison.OrdinalIgnoreCase);
    }

    internal static string Architecture(string path)
    {
        using (var stream = File.OpenRead(path))
        using (var reader = new BinaryReader(stream))
        {
            if (stream.Length < 64 || reader.ReadUInt16() != 0x5a4d) return "unknown";
            stream.Position = 0x3c; // PE header address in the DOS header
            uint header = reader.ReadUInt32();
            if (header < 64 || header > stream.Length - 6) return "unknown";
            stream.Position = header;
            if (reader.ReadUInt32() != 0x00004550) return "unknown";
            switch (reader.ReadUInt16())
            {
                case 0x014c: return "x86";
                case 0x8664: return "x64";
                default: return "unknown";
            }
        }
    }

    internal sealed class Signature
    {
        public string status { get; set; }
        public bool valid { get; set; }
        public string signer_subject { get; set; }
        public string issuer { get; set; }
        public string trust_status { get; set; }
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct TrustFile
    {
        internal uint Size;
        [MarshalAs(UnmanagedType.LPWStr)] internal string FilePath;
        internal IntPtr FileHandle, KnownSubject;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct TrustData
    {
        internal uint Size;
        internal IntPtr PolicyData, ClientData;
        internal uint UiChoice, RevocationChecks, UnionChoice;
        internal IntPtr FileInfo;
        internal uint StateAction;
        internal IntPtr StateData, UrlReference;
        internal uint ProviderFlags, UiContext;
        internal IntPtr SignatureSettings;
    }

    [DllImport("wintrust.dll", ExactSpelling = true)]
    private static extern int WinVerifyTrust(IntPtr window, ref Guid action, ref TrustData data);

    internal static Signature VerifySignature(string path)
    {
        var policy = new Guid("00AAC56B-CD44-11d0-8CC2-00C04FC295EE"); // generic Authenticode verification
        var file = new TrustFile { Size = (uint)Marshal.SizeOf(typeof(TrustFile)), FilePath = path };
        IntPtr address = Marshal.AllocHGlobal((int)file.Size);
        int trust;
        try
        {
            Marshal.StructureToPtr(file, address, false);
            var data = new TrustData { Size = (uint)Marshal.SizeOf(typeof(TrustData)),
                UiChoice = 2, UnionChoice = 1, FileInfo = address, StateAction = 1,
                ProviderFlags = 0x1000 }; // WTD_CACHE_ONLY_URL_RETRIEVAL
            try { trust = WinVerifyTrust(new IntPtr(-1), ref policy, ref data); }
            finally
            {
                data.StateAction = 2; // WTD_STATEACTION_CLOSE
                WinVerifyTrust(new IntPtr(-1), ref policy, ref data);
                Marshal.DestroyStructure(address, typeof(TrustFile));
            }
        }
        finally { Marshal.FreeHGlobal(address); }

        var signature = new Signature {
            valid = trust == 0, trust_status = "0x" + trust.ToString("X8"),
            status = trust == 0 ? "valid" : trust == unchecked((int)0x800B0100) ? "unsigned" : "untrusted"
        };
        try
        {
            using (var certificate = X509Certificate.CreateFromSignedFile(path))
            {
                signature.signer_subject = certificate.Subject;
                signature.issuer = certificate.Issuer;
            }
        }
        catch (CryptographicException) { }
        return signature;
    }
}
