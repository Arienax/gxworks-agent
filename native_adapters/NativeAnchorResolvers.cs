// Copyright 2026 Arienax
// Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Pe = PlcAi.NativeAdapter.NativeAbiInventory.PortableExecutable;

namespace PlcAi.NativeAdapter
{
    internal static class PrivateAnchorResolver
    {
        const string ContextSelection = "8D 4E F0 E8 ?? ?? ?? ?? 89 45 ?? 8D 45 ?? 50 8D 8E DC 00 00 00 E8 ?? ?? ?? ??";
        const string ConvertEntry = "B8 ?? ?? ?? ?? E8 ?? ?? ?? ?? 83 EC 38 8B 45 10 85 C0 53 56 8B F1 57 89 75 F0 74 ?? 83 20 00 8B 7D 08 8B 07 8B 5D 0C 89 03 8B 47 04 89 43 04 8D 43 08";
        const string ReportLoop = "E8 ?? ?? ?? ?? 85 C0 7C ?? FF 45 ?? 8B 45 ?? 83 45 ?? 64 83 45 ?? 44 3B 06 7C ??";
        const string ReleaseEntry = "55 8B EC 83 EC 34 53 56 8B D9 8B 43 04 57 33 FF C7 03 ?? ?? ?? ?? 39 38 74 ?? 8B 43 08";
        const string EnvelopeEntry = "83 EC 34 56 8B 74 24 3C 85 F6 0F 84 ?? ?? ?? ?? 0F B6 46 02 0F B6 54 30 02 66 8B 0E 83 C0 02 03 D0 8A 44 32 02";

        internal static uint Unique(IEnumerable<uint> matches, string anchor)
        {
            uint[] candidates = matches.Distinct().ToArray();
            if (candidates.Length != 1)
                throw new InvalidOperationException("native_anchor_matches: " + anchor + "=" + candidates.Length);
            return candidates[0];
        }

        internal static uint[] ReportLoopSites(Pe compiler)
        {
            return compiler.Instructions(ReportLoop).ToArray();
        }

        static uint ReportConverter(Pe compiler, uint[] sites)
        {
            return Unique(sites.Select(compiler.RelativeCall)
                .Where(target => compiler.Matches(target, ConvertEntry)), "ConvertPublicReport");
        }

        internal static int PublicReportStride(Pe compiler, uint[] sites)
        {
            ReportConverter(compiler, sites);
            return 100;
        }

        static uint ContextCall(Pe compiler, uint progress, uint check, bool select)
        {
            string name = select ? "SelectCompilerAdapter" : "CompilerContext";
            string entry = select ? "55 8B EC 51 51 56 8B 75 08 57 56 8B F9 E8" : "55 8B EC 51 51 8B 41 1C";
            uint[] calls = new[] { progress, check }.Select(method =>
            {
                uint hit = Unique(compiler.Instructions(ContextSelection, method, method + 128)
                    .Where(rva => (compiler.ReadRva(rva + 10) & 255) == (compiler.ReadRva(rva + 13) & 255)), name + ".public_entry");
                return compiler.RelativeCall(hit + (select ? 21u : 3u));
            }).ToArray();
            if (calls[0] != calls[1] || !compiler.Matches(calls[0], entry))
                throw new InvalidOperationException("native_anchor_cross_reference_differs: " + name);
            return calls[0];
        }

        internal static Dictionary<string, uint> ResolveCompiler(Pe compiler, uint progress, uint check, uint[] sites = null)
        {
            sites = sites ?? ReportLoopSites(compiler);
            uint convert = ReportConverter(compiler, sites);
            var cleanupCalls = new HashSet<uint>();
            foreach (uint call in sites.Where(rva => compiler.RelativeCall(rva) == convert))
            {
                foreach (string pattern in new[] { "8D 4D CC 88 5D FC E8 ?? ?? ?? ??", "8D 4D CC C6 45 FC 00 E8 ?? ?? ?? ??" })
                    foreach (uint cleanup in compiler.Instructions(pattern, call + 26, call + 42))
                        cleanupCalls.Add(compiler.RelativeCall(cleanup + (pattern.StartsWith("8D 4D CC 88", StringComparison.Ordinal) ? 6u : 7u)));
            }
            return new Dictionary<string, uint> {
                { "CompilerContext", ContextCall(compiler, progress, check, false) },
                { "SelectCompilerAdapter", ContextCall(compiler, progress, check, true) },
                { "ReleaseRawReports", Unique(cleanupCalls.Where(rva => compiler.Matches(rva, ReleaseEntry)
                    && compiler.Instructions("83 45 FC 44", rva, rva + 512).Any()), "ReleaseRawReports") },
                { "ConvertPublicReport", convert }
            };
        }

        internal static uint ResolveEnvelope(Pe compiler)
        {
            uint entry = Unique(compiler.Instructions(EnvelopeEntry), "ReadStructuredEnvelope");
            if (!compiler.Instructions("E8 ?? ?? ?? ??").Any(call => compiler.RelativeCall(call) == entry))
                throw new InvalidOperationException("native_anchor_missing_caller: ReadStructuredEnvelope");
            return entry;
        }
    }

    // Older TypeLibs describe their records with alignment applied by the
    // type-library generator. The public native wrappers still use packed rows.
    internal static class PublicRecordTransport
    {
        internal static void VerifyInitialize(Pe pe, uint entry, int declared)
        {
            if (declared == 52) return;
            One(pe, "83 EC 34 6A 0D 59 8B FC 8D 75 0C 50 F3 A5", entry, 96, "CompilerInitialize");
            One(pe, "C9 C2 3C 00", entry, 96, "CompilerInitialize.cleanup");
        }

        internal static void VerifyAnalysis(Pe pe, uint entry, int declared)
        {
            if (declared == 88) return;
            uint call = One(pe, "8B 08 57 FF 75 10 FF 75 0C E8 ?? ?? ?? ?? 85 C0", entry, 128, "ProgramAnalysis.call") + 9;
            uint body = pe.RelativeCall(call);
            One(pe, "6B C0 58 50 FF 15 ?? ?? ?? ?? 8B 5D 0C 89 03 8B 0E 6B C9 58", body, 320, "ProgramAnalysis.allocate");
            One(pe, "E8 ?? ?? ?? ?? 85 C0 7C ?? FF 45 10 8B 45 10 83 45 0C 58 3B 06 7C ??", body, 320, "ProgramAnalysis.stride");
        }

        internal static void VerifyAssignment(Pe pe, uint entry, int declared)
        {
            if (declared == 5) return;
            uint call = One(pe, "8B 08 57 FF 75 18 FF 75 14 FF 75 10 FF 75 0C E8 ?? ?? ?? ?? 85 C0", entry, 128, "DeviceAssignment.call") + 15;
            uint body = pe.RelativeCall(call);
            One(pe, "8D 04 BF 50 E8 ?? ?? ?? ?? 89 45 F0 8D 04 BF 50 53 FF 75 F0 E8 ?? ?? ?? ??", body, 250, "DeviceAssignment.key_stride");
        }

        static uint One(Pe pe, string pattern, uint start, uint length, string name)
        {
            return PrivateAnchorResolver.Unique(pe.Instructions(pattern, start, checked(start + length)), name);
        }
    }

    internal static class LiveAnchorResolver
    {
        internal static Dictionary<string, uint> Resolve(string name, Pe pe)
        {
            if (pe.Machine != 0x14c) throw new InvalidDataException("native_anchor_requires_x86");
            var rvas = new Dictionary<string, uint>();
            HashSet<uint> relocations = pe.Relocations();
            switch (name.ToLowerInvariant())
            {
                case "sc_mdi.dll":
                    rvas.Add("MdiManager", Target(pe, relocations, "MdiManager", "8B 41 1C C3 A1 ?? ?? ?? ?? C3 8B 44 24 04", 5));
                    break;
                case "ed_fbd.dll":
                    rvas.Add("FbdVtable", Target(pe, relocations, "FbdVtable", "8B F1 57 89 75 F0 C7 06 ?? ?? ?? ?? C7 86 9C 00 00", 8, true));
                    rvas.Add("InlineEditor", Target(pe, relocations, "InlineEditor", "8B 35 ?? ?? ?? ?? 57 A3 ?? ?? ?? ?? FF B3 B4 00 00", 8));
                    rvas.Add("NetworkClipboard", Target(pe, relocations, "NetworkClipboard", "8B 35 ?? ?? ?? ?? C7 05 ?? ?? ?? ?? 01 00 00 00 74", 8));
                    rvas.Add("AutoConnect", Target(pe, relocations, "AutoConnect", "00 89 BE 4C 01 00 00 A1 ?? ?? ?? ?? A3 ?? ?? ?? ??", 8));
                    if (rvas["AutoConnect"] != Target(pe, relocations, "AutoConnect.store", "89 86 DC 06 00 00 39 3D ?? ?? ?? ?? A3 ?? ?? ?? ??", 8))
                        throw new InvalidOperationException("native_anchor_cross_reference_differs: AutoConnect");
                    rvas.Add("ConnectionStage", Target(pe, relocations, "ConnectionStage", "01 FF 50 04 89 1F 83 3D ?? ?? ?? ?? 02 75 1E FF 76", 8));
                    rvas.Add("PendingNetwork", Target(pe, relocations, "PendingNetwork", "FF 15 ?? ?? ?? ?? 83 0D ?? ?? ?? ?? FF 83 0D ?? ?? ?? ??", 8));
                    break;
                case "sc_edit.dll":
                    const string constructor = "C7 06 ?? ?? ?? ?? EB 02 33 F6 83 4D FC FF 89 35 ?? ?? ?? ?? FF 15";
                    rvas.Add("Editor", Target(pe, relocations, "Editor", constructor, 16));
                    rvas.Add("EditorVtable", Target(pe, relocations, "EditorVtable", constructor, 2, true));
                    rvas.Add("BoxVtable", Target(pe, relocations, "BoxVtable", "89 46 5C 89 46 1E C7 06 ?? ?? ?? ?? C7 46 04 01 00", 8, true));
                    if (rvas["BoxVtable"] != Target(pe, relocations, "BoxVtable.copy", "D9 E8 A0 13 FF FF C7 03 ?? ?? ?? ?? 33 C0 89 43 4E", 8, true))
                        throw new InvalidOperationException("native_anchor_cross_reference_differs: BoxVtable");
                    break;
                default: throw new ArgumentException("native_editor_module_unknown: " + name);
            }
            return rvas;
        }

        internal static string RttiType(Pe pe, HashSet<uint> relocations, uint vtable)
        {
            // The x86 MSVC CompleteObjectLocator pointer precedes the first
            // callable entry. Its type-descriptor and class-hierarchy pointers
            // must also be image relocations. Some editor builds omit RTTI.
            if (vtable < 4 || !relocations.Contains(vtable - 4)) return null;
            uint locator = unchecked(pe.ReadRva(vtable - 4) - pe.ImageBase);
            if (!pe.HasSectionFlags(locator, 0x40000000, 0xa0000000) || pe.ReadRva(locator) != 0 ||
                !relocations.Contains(locator + 12) || !relocations.Contains(locator + 16)) return null;
            uint descriptor = unchecked(pe.ReadRva(locator + 12) - pe.ImageBase);
            uint hierarchy = unchecked(pe.ReadRva(locator + 16) - pe.ImageBase);
            if (!pe.HasSectionFlags(descriptor, 0x40000000, 0x20000000) ||
                !pe.HasSectionFlags(hierarchy, 0x40000000, 0xa0000000)) return null;
            string name = pe.Ascii(descriptor + 8);
            return name.StartsWith(".?AV", StringComparison.Ordinal) || name.StartsWith(".?AU", StringComparison.Ordinal) ? name : null;
        }

        static uint Target(Pe pe, HashSet<uint> relocations, string name, string pattern, uint operand, bool vtable = false)
        {
            var matches = pe.Instructions(pattern).Select(rva => rva + operand).Where(relocations.Contains)
                .Select(rva => unchecked(pe.ReadRva(rva) - pe.ImageBase));
            uint[] valid = matches.Where(rva => (rva & 3) == 0 &&
                (vtable ? IsVtable(pe, relocations, rva) : pe.HasSectionFlags(rva, 0xc0000000, 0x20000000))).Distinct().ToArray();
            if (vtable)
            {
                var typed = valid.Where(rva => RttiType(pe, relocations, rva) != null).ToArray();
                if (typed.Length > 0) return PrivateAnchorResolver.Unique(typed, name + ".rtti");
            }
            return PrivateAnchorResolver.Unique(valid, name);
        }

        static bool IsVtable(Pe pe, HashSet<uint> relocations, uint rva)
        {
            if (!pe.HasSectionFlags(rva, 0x40000000, 0xa0000000)) return false;
            return relocations.Contains(rva) && relocations.Contains(rva + 4)
                && pe.HasSectionFlags(unchecked(pe.ReadRva(rva) - pe.ImageBase), 0x20000000, 0)
                && pe.HasSectionFlags(unchecked(pe.ReadRva(rva + 4) - pe.ImageBase), 0x20000000, 0);
        }
    }
}
