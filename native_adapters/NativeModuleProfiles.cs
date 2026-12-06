// Copyright 2026 Arienax
// Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

using System;
using System.IO;
using System.Security.Cryptography;

namespace PlcAi.NativeAdapter
{
    internal static class NativeModuleProfiles
    {
        internal static string Fingerprint(string path)
        {
            using (var stream = File.OpenRead(path))
            using (var sha = SHA256.Create())
                return BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
        }
    }
}
