// Copyright 2026 Arienax
// SPDX-License-Identifier: AGPL-3.0-only
// GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Text;
using PlcAi.NativeAdapter;
using System.Threading;
using System.Web.Script.Serialization;

namespace PlcAi.GxSimulator2Gateway
{
    internal sealed class GatewayException : Exception
    {
        public readonly int HttpStatus;
        public readonly string ErrorCode;
        public readonly Dictionary<string, object> Details;

        public GatewayException(int httpStatus, string errorCode, string message,
            Dictionary<string, object> details = null)
            : base(message)
        {
            HttpStatus = httpStatus;
            ErrorCode = errorCode;
            Details = details;
        }
    }

    internal sealed class GatewayConfig
    {
        public readonly int Port;
        public readonly string Token;
        public readonly string ProgId;

        public GatewayConfig()
        {
            Port = ReadInt("GX_SIMULATOR_GATEWAY_PORT", 17831, 1024, 65535);
            Token = (Environment.GetEnvironmentVariable("GX_SIMULATOR_GATEWAY_TOKEN") ?? "").Trim();
            ProgId = (Environment.GetEnvironmentVariable("GX_MX_COMPONENT_PROGID") ?? "").Trim();
            if (Token.Length < 16)
            {
                throw new InvalidOperationException(
                    "GX_SIMULATOR_GATEWAY_TOKEN must contain at least 16 characters."
                );
            }
            if (ProgId.Length > 0 && ProgId.IndexOf("ActProgType", StringComparison.OrdinalIgnoreCase) < 0)
            {
                throw new InvalidOperationException(
                    "Only an ActProgType ProgID is allowed because the route must be fixed to GX Simulator2."
                );
            }
        }

        private static int ReadInt(string name, int fallback, int minimum, int maximum)
        {
            int value;
            string raw = Environment.GetEnvironmentVariable(name);
            if (String.IsNullOrWhiteSpace(raw))
            {
                return fallback;
            }
            if (!Int32.TryParse(raw, NumberStyles.Integer, CultureInfo.InvariantCulture, out value)
                || value < minimum || value > maximum)
            {
                throw new InvalidOperationException(name + " is outside its allowed range.");
            }
            return value;
        }
    }

    internal sealed class MxSimulatorConnection : IDisposable
    {
        // MX Component Version 4/5 constants from Mitsubishi's programming manual.
        // UNIT_SIMULATOR2 proves that this process cannot select a physical PLC route.
        private const int UnitSimulator2 = 0x30;
        private const int CpuFx3UC = 0x208;
        private const int TargetSimulatorForFxCpu = 0;
        private readonly string _configuredProgId;
        private dynamic _control;
        private string _activeProgId = "";
        private string _targetBinding = "";
        private int _requestedCpuType = CpuFx3UC;
        private int _requestedModelCode = 0xF3;
        private int _observedCpuType = 0;
        private string _observedCpuName = "";

        public string TargetBinding { get { return _targetBinding; } }

        public MxSimulatorConnection(string configuredProgId)
        {
            _configuredProgId = configuredProgId ?? "";
        }

        public bool Connected
        {
            get { return _control != null; }
        }

        public string ActiveProgId
        {
            get { return _activeProgId; }
        }

        public static int SimulatorUnitType
        {
            get { return UnitSimulator2; }
        }

        private IEnumerable<string> CandidateProgIds()
        {
            if (!String.IsNullOrWhiteSpace(_configuredProgId))
            {
                yield return _configuredProgId;
                yield break;
            }
            yield return "ActProgType.ActProgType";
            yield return "ActProgType64.ActProgType64";
        }

        public string FindAvailableProgId()
        {
            foreach (string progId in CandidateProgIds())
            {
                try
                {
                    if (Type.GetTypeFromProgID(progId, false) != null)
                    {
                        return progId;
                    }
                }
                catch (COMException)
                {
                }
            }
            return "";
        }

        public IDictionary<string, object> Connect(int expectedCpuType, int expectedModelCode)
        {
            if (expectedCpuType < 1 || expectedCpuType > 65535 || expectedModelCode < 1 || expectedModelCode > 65535)
                throw new ArgumentException("invalid_simulator_cpu_type");
            if (Connected)
            {
                if (expectedCpuType != _requestedCpuType || expectedModelCode != _requestedModelCode)
                    throw new GatewayException(409, "SIMULATOR_TARGET_MISMATCH", "The open simulator belongs to another CPU target.");
                return RouteDetails();
            }
            string progId = FindAvailableProgId();
            if (String.IsNullOrEmpty(progId))
            {
                throw new GatewayException(
                    503,
                    "MX_COMPONENT_UNAVAILABLE",
                    "MX Component ActProgType is not installed for this gateway architecture."
                );
            }

            object candidate = null;
            try
            {
                Type type = Type.GetTypeFromProgID(progId, true);
                candidate = Activator.CreateInstance(type);
                dynamic control = candidate;
                control.ActCpuType = expectedCpuType;
                control.ActUnitType = UnitSimulator2;
                control.ActTargetSimulator = TargetSimulatorForFxCpu;

                int unitType = Convert.ToInt32(control.ActUnitType, CultureInfo.InvariantCulture);
                int cpuType = Convert.ToInt32(control.ActCpuType, CultureInfo.InvariantCulture);
                int target = Convert.ToInt32(control.ActTargetSimulator, CultureInfo.InvariantCulture);
                if (unitType != UnitSimulator2 || cpuType != expectedCpuType || target != TargetSimulatorForFxCpu)
                {
                    throw new GatewayException(
                        500,
                        "ROUTE_ATTESTATION_FAILED",
                        "MX Component did not retain the required GX Simulator2-only route."
                    );
                }

                int result = Convert.ToInt32(control.Open(), CultureInfo.InvariantCulture);
                if (result != 0)
                {
                    throw new GatewayException(
                        503,
                        "SIMULATOR_CONNECT_FAILED",
                        "MX Component could not open GX Simulator2 (" + FormatMxCode(result) + ")."
                    );
                }
                string observedName;
                int observedType;
                result = Convert.ToInt32(control.GetCpuType(out observedName, out observedType), CultureInfo.InvariantCulture);
                if (result != 0 || observedType != expectedModelCode)
                {
                    control.Close();
                    throw new GatewayException(409, "SIMULATOR_TARGET_MISMATCH",
                        "Simulator CPU does not match the Core-selected model code (expected=" + expectedModelCode
                        + ", observed=" + observedType + ", code=" + FormatMxCode(result) + ").");
                }
                _control = control;
                _requestedCpuType = expectedCpuType;
                _requestedModelCode = expectedModelCode;
                _observedCpuType = observedType;
                _observedCpuName = observedName;
                _activeProgId = progId;
                _targetBinding = Guid.NewGuid().ToString("N");
                candidate = null;
                return RouteDetails();
            }
            catch (GatewayException)
            {
                throw;
            }
            catch (Exception error)
            {
                throw new GatewayException(
                    503,
                    "SIMULATOR_CONNECT_FAILED",
                    "GX Simulator2 connection failed: " + error.Message
                );
            }
            finally
            {
                ReleaseComObject(candidate);
            }
        }

        public IDictionary<string, object> RouteDetails()
        {
            Dictionary<string, object> result = new Dictionary<string, object>();
            result["simulator_only"] = true;
            result["route"] = "GX Simulator2";
            result["unit_type"] = UnitSimulator2;
            result["cpu_type"] = _requestedCpuType;
            result["observed_cpu_type"] = _observedCpuType;
            result["observed_cpu_name"] = _observedCpuName;
            result["target_simulator"] = TargetSimulatorForFxCpu;
            result["prog_id"] = _activeProgId;
            result["connected"] = Connected;
            result["target_binding"] = _targetBinding;
            return result;
        }

        public IDictionary<string, object> ReadMany(List<DeviceCall> calls)
        {
            EnsureConnected();
            Dictionary<string, object> values = new Dictionary<string, object>();
            foreach (DeviceCall call in calls)
            {
                int data = 0;
                int result = Convert.ToInt32(_control.GetDevice(call.Device, out data), CultureInfo.InvariantCulture);
                if (result != 0)
                    throw new GatewayException(502, "MX_READ_FAILED", "MX Component read failed (" + FormatMxCode(result) + ").");
                values[call.Key] = data;
            }
            return values;
        }

        public void WriteMany(List<DeviceCall> calls)
        {
            EnsureConnected();
            WriteCalls(calls, "MX_WRITE_FAILED");
        }

        public void WriteBound(List<DeviceCall> calls, string binding)
        {
            // Route() serializes requests on the COM thread. No reconnect can
            // replace this target between checking the binding and SetDevice.
            if (!Connected || String.IsNullOrEmpty(binding) || binding != _targetBinding)
                throw new GatewayException(409, "STALE_SIMULATOR_TARGET", "Simulator connection changed; discover the target again.");
            if ((int)_control.ActUnitType != UnitSimulator2 || (int)_control.ActTargetSimulator != TargetSimulatorForFxCpu
                || (int)_control.ActCpuType != _requestedCpuType)
                throw new GatewayException(409, "ROUTE_ATTESTATION_FAILED", "Simulator route changed.");
            string name;
            int model;
            int result = Convert.ToInt32(_control.GetCpuType(out name, out model), CultureInfo.InvariantCulture);
            if (result != 0 || model != _observedCpuType || name != _observedCpuName)
                throw new GatewayException(409, "SIMULATOR_TARGET_MISMATCH", "Simulator CPU changed.");
            WriteMany(calls);
        }

        private void WriteCalls(List<DeviceCall> calls, string code)
        {
            for (int completed = 0; completed < calls.Count; completed++)
            {
                DeviceCall call = calls[completed];
                int? result = null;
                string reason;
                try
                {
                    result = Convert.ToInt32(_control.SetDevice(call.Device, call.Value), CultureInfo.InvariantCulture);
                    if (result == 0) continue;
                    reason = FormatMxCode(result.Value);
                }
                catch (Exception error)
                {
                    // A thrown COM call has no acknowledged outcome for this point.
                    reason = error.Message;
                }
                List<string> keys = calls.ConvertAll(item => item.Key);
                throw new GatewayException(502, code, "MX Component write failed at " + call.Key
                    + " after " + completed + " successful writes (" + reason + ").",
                    new Dictionary<string, object> {
                        { "completed_count", completed }, { "partial_write", completed > 0 },
                        { "written_devices", keys.GetRange(0, completed) }, { "failed_device", call.Key },
                        { "remaining_devices", keys.GetRange(completed + 1, calls.Count - completed - 1) },
                        { "mx_return_code", result }
                    });
            }
        }

        private void CpuStatus(int operation, string code)
        {
            int result = Convert.ToInt32(_control.SetCpuStatus(operation), CultureInfo.InvariantCulture);
            if (result != 0)
                throw new GatewayException(502, code, "MX Component CPU operation failed (" + FormatMxCode(result) + ").");
        }

        public IDictionary<string, object> ResetCpu(List<DeviceCall> clear, List<DeviceCall> initial, string initialPhase)
        {
            if (initialPhase != "before_reset" && initialPhase != "after_reset")
                throw new ArgumentException("invalid_reset_initial_phase");
            EnsureConnected();
            // Both complete plans have been checked by the request parser before
            // the FIRST side effect. Python owns which devices/values they contain.
            CpuStatus(1, "MX_CPU_STOP_FAILED");
            Thread.Sleep(100);
            if (initialPhase == "before_reset")
            {
                WriteCalls(clear, "MX_DEVICE_CLEAR_FAILED");
                WriteCalls(initial, "MX_INITIALIZE_FAILED");
            }
            // Native ordering is essential: Simulator2 can resume scanning during
            // RESET itself. Initial values must be applied BEFORE that native call.
            CpuStatus(3, "MX_CPU_RESET_FAILED");
            Thread.Sleep(100);
            if (initialPhase == "after_reset")
            {
                CpuStatus(1, "MX_CPU_STOP_FAILED");
                WriteCalls(clear, "MX_DEVICE_CLEAR_FAILED");
                WriteCalls(initial, "MX_INITIALIZE_FAILED");
            }
            CpuStatus(0, "MX_CPU_RUN_FAILED");
            List<string> cleared = new List<string>();
            Dictionary<string, int> initialized = new Dictionary<string, int>();
            foreach (DeviceCall call in clear) cleared.Add(call.Key);
            foreach (DeviceCall call in initial) initialized.Add(call.Key, call.Value);
            // Native calls succeeding is NOT evidence that the PLC is running.
            // Python Core verifies the model-specific run monitor separately.
            return new Dictionary<string, object>
            {
                { "reset", true }, { "cleared_devices", cleared.ToArray() },
                { "initial_values", initialized }, { "initial_phase", initialPhase }
            };
        }

        public void Disconnect()
        {
            object current = _control;
            _control = null;
            _activeProgId = "";
            _targetBinding = "";
            _observedCpuType = 0;
            _observedCpuName = "";
            if (current == null)
            {
                return;
            }
            try
            {
                dynamic control = current;
                control.Close();
            }
            catch (Exception)
            {
            }
            finally
            {
                ReleaseComObject(current);
            }
        }

        private void EnsureConnected()
        {
            if (!Connected)
            {
                throw new GatewayException(409, "NOT_CONNECTED", "GX Simulator2 is not connected.");
            }
        }

        private static string FormatMxCode(int code)
        {
            return "0x" + unchecked((uint)code).ToString("X8", CultureInfo.InvariantCulture);
        }

        private static void ReleaseComObject(object value)
        {
            if (value != null && Marshal.IsComObject(value))
            {
                try
                {
                    Marshal.FinalReleaseComObject(value);
                }
                catch (Exception)
                {
                }
            }
        }

        public void Dispose()
        {
            Disconnect();
        }
    }

    internal sealed class HttpRequestData
    {
        public string Method = "";
        public string Path = "";
        public readonly Dictionary<string, string> Headers = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        public string Body = "";
    }

    internal sealed class LoopbackGateway : IDisposable
    {
        private const int MaximumHeaderBytes = 16384;
        private const int MaximumBodyBytes = 65536;
        private readonly GatewayConfig _config;
        private readonly JavaScriptSerializer _json = new JavaScriptSerializer();
        private readonly MxSimulatorConnection _mx;
        private TcpListener _listener;
        private volatile bool _running;

        public LoopbackGateway(GatewayConfig config)
        {
            _config = config;
            _mx = new MxSimulatorConnection(config.ProgId);
            _json.MaxJsonLength = MaximumBodyBytes;
        }

        public void Run()
        {
            _listener = new TcpListener(IPAddress.Loopback, _config.Port);
            _listener.Start(8);
            _running = true;
            Console.WriteLine("GX Simulator2 gateway listening on 127.0.0.1:" + _config.Port.ToString(CultureInfo.InvariantCulture));
            while (_running)
            {
                TcpClient client;
                try
                {
                    client = _listener.AcceptTcpClient();
                }
                catch (SocketException)
                {
                    if (_running) throw;
                    break;
                }
                catch (ObjectDisposedException)
                {
                    if (_running) throw;
                    break;
                }
                // A lost HTTP reply must not close the listener or its MX session.
                // Finish an accepted write in order, even if the caller times out.
                try
                {
                    using (client)
                    {
                        // Socket I/O only. The client separately budgets for
                        // sequential MX calls while waiting for the response.
                        client.ReceiveTimeout = 75000;
                        client.SendTimeout = 75000;
                        Handle(client);
                    }
                }
                catch (IOException error)
                {
                    Console.Error.WriteLine("Simulator2 client I/O error: " + error.Message);
                }
                catch (SocketException error)
                {
                    Console.Error.WriteLine("Simulator2 client socket error: " + error.Message);
                }
            }
        }

        public void Stop()
        {
            _running = false;
            if (_listener != null)
            {
                try { _listener.Stop(); } catch (Exception) { }
            }
        }

        private void Handle(TcpClient client)
        {
            NetworkStream stream = client.GetStream();
            int status = 200;
            Dictionary<string, object> response;
            try
            {
                HttpRequestData request = ReadRequest(stream);
                response = Route(request);
                response["ok"] = true;
            }
            catch (GatewayException error)
            {
                status = error.HttpStatus;
                response = Error(error.ErrorCode, error.Message);
                if (error.Details != null) response["details"] = error.Details;
            }
            catch (ArgumentException error)
            {
                status = 400;
                response = Error("INVALID_NATIVE_REQUEST", error.Message);
            }
            catch (IOException) { throw; }
            catch (SocketException) { throw; }
            catch (Exception error)
            {
                status = 500;
                response = Error("INTERNAL_ERROR", error.Message);
            }
            WriteResponse(stream, status, response);
        }

        private Dictionary<string, object> Route(HttpRequestData request)
        {
            if (request.Method == "GET" && request.Path == "/health")
            {
                Dictionary<string, object> health = new Dictionary<string, object>();
                health["service"] = "plc-ai-gx-simulator2-gateway";
                health["protocol_version"] = 3;
                health["gateway_version"] = "3.1";
                health["capabilities"] = new Dictionary<string, object>
                {
                    { "device_read", true },
                    { "device_write", true },
                    { "bound_device_write", true },
                    { "cpu_reset", true },
                    { "scan_monitor", true },
                    { "native_device_plan", true },
                    { "target_cpu_binding", true }, { "model_code_binding", true }, { "reset_initial_phase", true }
                };
                health["simulator_only"] = true;
                health["route"] = "GX Simulator2";
                health["unit_type"] = MxSimulatorConnection.SimulatorUnitType;
                health["mx_component_available"] = _mx.Connected || !String.IsNullOrEmpty(_mx.FindAvailableProgId());
                health["connected"] = _mx.Connected;
                health["prog_id"] = _mx.ActiveProgId;
                health["target_binding"] = _mx.Connected ? _mx.TargetBinding : "";
                if (_mx.Connected)
                    foreach (KeyValuePair<string, object> detail in _mx.RouteDetails())
                        health[detail.Key] = detail.Value;
                return health;
            }

            RequireToken(request);
            if (request.Method == "POST" && request.Path == "/observations/read")
            {
                Dictionary<string, object> payload = ParseObject(request.Body);
                NativeRequest.Fields(payload, "protocol_version", "devices", "target_binding");
                NativeRequest.Version(payload, 3);
                object supplied;
                if (!payload.TryGetValue("target_binding", out supplied) || !(supplied is string)
                    || !_mx.Connected || (string)supplied != _mx.TargetBinding)
                    throw new GatewayException(409, "STALE_SIMULATOR_TARGET", "Simulator connection changed; discover the target again.");
                List<DeviceCall> calls = NativeRequest.Devices(payload["devices"], false, 64, false);
                return new Dictionary<string, object> {
                    { "values", _mx.ReadMany(calls) }, { "target_binding", _mx.TargetBinding },
                    { "simulator_only", true }, { "route", "GX Simulator2" }
                };
            }
            if (request.Method == "POST" && request.Path == "/connect")
            {
                Dictionary<string, object> payload = ParseObject(request.Body);
                int cpuType = 0x208; // Compatibility for the original FX3U client.
                int modelCode = 0xF3;
                if (payload.Count != 0)
                {
                    NativeRequest.Fields(payload, "protocol_version", "cpu_type", "model_code");
                    NativeRequest.Version(payload, 3);
                    cpuType = NativeRequest.Integer(payload["cpu_type"]);
                    modelCode = NativeRequest.Integer(payload["model_code"]);
                }
                return new Dictionary<string, object>(_mx.Connect(cpuType, modelCode));
            }
            if (request.Method == "POST" && request.Path == "/disconnect")
            {
                _mx.Disconnect();
                return new Dictionary<string, object> { { "connected", false } };
            }
            if (request.Method == "POST" && request.Path == "/devices/read")
            {
                Dictionary<string, object> payload = ParseObject(request.Body);
                NativeRequest.Fields(payload, "protocol_version", "devices");
                NativeRequest.Version(payload, 3);
                List<DeviceCall> calls = NativeRequest.Devices(payload["devices"], false, 256, false);
                return new Dictionary<string, object> { { "values", _mx.ReadMany(calls) } };
            }
            if (request.Method == "POST" && request.Path == "/devices/write")
            {
                Dictionary<string, object> payload = ParseObject(request.Body);
                bool bound = payload.ContainsKey("target_binding");
                if (bound) NativeRequest.Fields(payload, "protocol_version", "devices", "target_binding");
                else NativeRequest.Fields(payload, "protocol_version", "devices");
                NativeRequest.Version(payload, 3);
                List<DeviceCall> calls = NativeRequest.Devices(payload["devices"], true, 256, false);
                if (bound)
                {
                    _mx.WriteBound(calls, payload["target_binding"] as string);
                    return new Dictionary<string, object> {
                        { "written", calls.Count }, { "target_binding", _mx.TargetBinding },
                        { "simulator_only", true }, { "route", "GX Simulator2" }
                    };
                }
                _mx.WriteMany(calls);
                return new Dictionary<string, object> { { "written", calls.Count } };
            }
            if (request.Method == "POST" && request.Path == "/cpu/reset")
            {
                Dictionary<string, object> payload = ParseObject(request.Body);
                string phase = "before_reset";
                if (payload.ContainsKey("initial_phase"))
                {
                    NativeRequest.Fields(payload, "protocol_version", "clear", "initial", "initial_phase");
                    phase = payload["initial_phase"] as string;
                }
                else NativeRequest.Fields(payload, "protocol_version", "clear", "initial");
                NativeRequest.Version(payload, 3);
                List<DeviceCall> clear = NativeRequest.Devices(payload["clear"], true, 256, true);
                List<DeviceCall> initial = NativeRequest.Devices(payload["initial"], true, 256, true);
                return new Dictionary<string, object>(_mx.ResetCpu(clear, initial, phase));
            }
            if (request.Method == "POST" && request.Path == "/shutdown")
            {
                _mx.Disconnect();
                _running = false;
                return new Dictionary<string, object> { { "stopping", true } };
            }
            throw new GatewayException(404, "NOT_FOUND", "Unknown gateway endpoint.");
        }

        private void RequireToken(HttpRequestData request)
        {
            string supplied;
            if (!request.Headers.TryGetValue("X-PLC-Gateway-Token", out supplied)
                || !ConstantTimeEquals(supplied, _config.Token))
            {
                throw new GatewayException(401, "UNAUTHORIZED", "A valid gateway token is required.");
            }
        }

        private static bool ConstantTimeEquals(string left, string right)
        {
            byte[] a = Encoding.UTF8.GetBytes(left ?? "");
            byte[] b = Encoding.UTF8.GetBytes(right ?? "");
            int difference = a.Length ^ b.Length;
            int length = Math.Max(a.Length, b.Length);
            for (int index = 0; index < length; index++)
            {
                byte av = index < a.Length ? a[index] : (byte)0;
                byte bv = index < b.Length ? b[index] : (byte)0;
                difference |= av ^ bv;
            }
            return difference == 0;
        }

        private Dictionary<string, object> ParseObject(string body)
        {
            object value;
            try
            {
                value = _json.DeserializeObject(body ?? "");
            }
            catch (Exception)
            {
                throw new GatewayException(400, "INVALID_JSON", "Request body must be valid JSON.");
            }
            Dictionary<string, object> result = value as Dictionary<string, object>;
            if (result == null)
            {
                throw new GatewayException(400, "INVALID_JSON", "Request body must be a JSON object.");
            }
            return result;
        }

        private static HttpRequestData ReadRequest(NetworkStream stream)
        {
            MemoryStream headerBuffer = new MemoryStream();
            int matched = 0;
            byte[] terminator = new byte[] { 13, 10, 13, 10 };
            while (headerBuffer.Length < MaximumHeaderBytes)
            {
                int value = stream.ReadByte();
                if (value < 0)
                {
                    throw new GatewayException(400, "INVALID_HTTP", "Connection ended before the HTTP headers completed.");
                }
                headerBuffer.WriteByte((byte)value);
                if ((byte)value == terminator[matched])
                {
                    matched++;
                    if (matched == terminator.Length)
                    {
                        break;
                    }
                }
                else
                {
                    matched = (byte)value == terminator[0] ? 1 : 0;
                }
            }
            if (matched != terminator.Length)
            {
                throw new GatewayException(431, "HEADERS_TOO_LARGE", "HTTP headers are too large.");
            }
            string headerText = Encoding.ASCII.GetString(headerBuffer.ToArray());
            string[] lines = headerText.Split(new string[] { "\r\n" }, StringSplitOptions.None);
            string[] requestLine = lines[0].Split(' ');
            if (requestLine.Length < 2)
            {
                throw new GatewayException(400, "INVALID_HTTP", "Invalid HTTP request line.");
            }
            HttpRequestData request = new HttpRequestData();
            request.Method = requestLine[0].ToUpperInvariant();
            request.Path = requestLine[1].Split('?')[0];
            for (int index = 1; index < lines.Length; index++)
            {
                int separator = lines[index].IndexOf(':');
                if (separator > 0)
                {
                    request.Headers[lines[index].Substring(0, separator).Trim()] = lines[index].Substring(separator + 1).Trim();
                }
            }
            string rawLength;
            int contentLength = 0;
            if (request.Headers.TryGetValue("Content-Length", out rawLength)
                && (!Int32.TryParse(rawLength, out contentLength) || contentLength < 0))
            {
                throw new GatewayException(400, "INVALID_HTTP", "Invalid Content-Length header.");
            }
            if (contentLength > MaximumBodyBytes)
            {
                throw new GatewayException(413, "BODY_TOO_LARGE", "Request body is too large.");
            }
            byte[] body = new byte[contentLength];
            int offset = 0;
            while (offset < contentLength)
            {
                int read = stream.Read(body, offset, contentLength - offset);
                if (read <= 0)
                {
                    throw new GatewayException(400, "INVALID_HTTP", "Connection ended before the request body completed.");
                }
                offset += read;
            }
            request.Body = Encoding.UTF8.GetString(body);
            return request;
        }

        private void WriteResponse(NetworkStream stream, int status, Dictionary<string, object> payload)
        {
            byte[] body = Encoding.UTF8.GetBytes(_json.Serialize(payload));
            string reason = status == 200 ? "OK"
                : status == 400 ? "Bad Request"
                : status == 401 ? "Unauthorized"
                : status == 403 ? "Forbidden"
                : status == 404 ? "Not Found"
                : status == 409 ? "Conflict"
                : status == 413 ? "Payload Too Large"
                : status == 431 ? "Request Header Fields Too Large"
                : status == 502 ? "Bad Gateway"
                : status == 503 ? "Service Unavailable"
                : "Internal Server Error";
            string headers = "HTTP/1.1 " + status.ToString(CultureInfo.InvariantCulture) + " " + reason + "\r\n"
                + "Content-Type: application/json; charset=utf-8\r\n"
                + "Content-Length: " + body.Length.ToString(CultureInfo.InvariantCulture) + "\r\n"
                + "Cache-Control: no-store\r\n"
                + "Connection: close\r\n\r\n";
            byte[] head = Encoding.ASCII.GetBytes(headers);
            stream.Write(head, 0, head.Length);
            stream.Write(body, 0, body.Length);
            stream.Flush();
        }

        private static Dictionary<string, object> Error(string code, string message)
        {
            return new Dictionary<string, object>
            {
                { "ok", false },
                { "error_code", code },
                { "error", message }
            };
        }

        public void Dispose()
        {
            Stop();
            _mx.Dispose();
        }
    }

    internal static class Program
    {
        [STAThread]
        private static int Main()
        {
            try
            {
                GatewayConfig config = new GatewayConfig();
                using (LoopbackGateway gateway = new LoopbackGateway(config))
                {
                    Console.CancelKeyPress += delegate(object sender, ConsoleCancelEventArgs args)
                    {
                        args.Cancel = true;
                        gateway.Stop();
                    };
                    gateway.Run();
                }
                return 0;
            }
            catch (Exception error)
            {
                Console.Error.WriteLine(error.Message);
                return 1;
            }
        }
    }
}
