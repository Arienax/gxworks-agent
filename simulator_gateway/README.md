# GX Simulator2 Gateway

The GX Simulator2 Gateway is an isolated local helper process that decouples Mitsubishi MX Component and GX Simulator2 COM interop from the Python application runtime.

To maintain strict security isolation, the gateway:
- Binds strictly to the loopback interface (`127.0.0.1`);
- Requires a cryptographically random, per-process bearer token for every endpoint except `/health`;
- Hardcodes `ActProgType.ActUnitType` to `UNIT_SIMULATOR2` (`0x30`), completely preventing any network route from reaching physical PLC hardware.

Protocol version 3 binds `ActCpuType` and the expected returned model code to the CPU selected by Python Core. The legacy empty connection request defaults to FX3U/FX3UC (`ActCpuType = 0x208`, expected model code `0xF3`). The adapter sets `ActTargetSimulator = 0`. Typed test plans use ordinary `X`, `M` and `D` stimuli. Interactive MCP writes and raw scenario steps also support ordinary `Y`, `S` and current values of `T` and `C`. CPU-owned special devices remain read-only.

### CPU selection

`connect_simulator(plc_model="Q06UDEH")` selects an explicitly registered FX/Q/L CPU. Omitting the model reuses an existing connected target; the initial legacy default remains FX3U. Discovery, device reads, RUN status and traces retain the connected model. A trace without `config.plc_model` inherits the target model; an explicitly different model is rejected.

The catalog in `resources/instructions/control_runtime.json` covers 55 programmable GX Works2 menu selections (42 Q, 5 L and 8 FX), including their combined-menu aliases. These are documented connection mappings, not a claim of live validation on every CPU or every MX Component edition. FX0S/FX0 and FX1 remain unavailable because their independent returned model codes have not been established; parameter-only remote I/O targets and Simulator3 CPUs are not included. MX Component connection errors remain visible.

`GET /health` returns the selected `cpu_type`, actual `observed_cpu_type` and `observed_cpu_name`. Some Q models share a returned model code, so Core also checks the returned CPU name for those entries. `ActCpuType` alone is a requested setting, not proof of the connected model. Rebuild the bundled gateway after this update; an older multi-model gateway without identity in health must be rebuilt before target discovery.

Simulator reads use the model's numbering, radix and address regions for X/Y/M/D/S/T/C, with T/C mapped to current-value devices TN/CN, plus explicitly registered RUN/error monitors. Simulator input plans remain limited to X/M/D. Physical-device access policies are unchanged. Address validity does not establish the current project's allocated memory; the native simulator can still reject an unallocated device.

CPU firmware-version checks remain opt-in. This model routing does not add default firmware checks.

## Building and Running

Compile the gateway executable outside the source tree:

```powershell
powershell -ExecutionPolicy Bypass -File tools\build_simulator_gateway.ps1
```

At runtime, generate a random token containing at least 16 characters, export it to the `GX_SIMULATOR_GATEWAY_TOKEN` environment variable, and start the compiled executable. The Python application runtime consumes this same environment variable to authenticate requests.

## Local MCP

Start GX Simulator2 in GX Works2. In MCP `--mode local`, call `connect_simulator` with the matching CPU and copy the returned `targets[0].target_ref`. A selected Agent project is optional. When upgrading from an older gateway, run the build command above and restart the gateway. The MCP writer requires the `bound_device_write` capability introduced in gateway 3.1.

Use `write_simulator_devices` to change up to 64 devices and read them back. For example, pass `{"target_ref":"<ref>","values":{"M0":1,"D10":120}}`. Compare `writes` with `values`. The running program can overwrite a device on its next scan. A batch uses sequential MX Component calls. If one fails, previous writes can remain in effect.

Use `run_simulator_scenario` to test a running program. For a program in which Y0 follows X0, try the following arguments.

```json
{
  "target_ref": "<ref>",
  "steps": [
    {"label":"press","writes":{"X0":1},"wait_ms":150,"reads":["Y0"],"expect":{"Y0":1}},
    {"label":"release","writes":{"X0":0},"wait_ms":150,"reads":["Y0"],"expect":{"Y0":0}}
  ]
}
```

Each of the 1–32 steps writes, waits (default 150 ms, maximum 15 seconds per step and 45 seconds total), reads and compares. Include each expected device in that step's `reads`. Use booleans or 0/1 for bits, −32768 to 65535 for 16-bit words, and signed 32-bit integers for supported wide counters. Word comparisons use the 16-bit pattern. An assertion mismatch records the actual value and continues. A connection change, CPU stop or I/O error interrupts execution. Inspect `passed`, `code`, the zero-based `failed_step`, and `steps[].mismatches`. Coverage lists the devices actually written and observed.

For typed tests, replace `steps` with the original `config`, the `suite` from `prepare_simulator_scenario`, or its `view_ref` in the same MCP session. Review `results[].assertions` and `results[].invariant_violations`. Use the new execution `view_ref` with `get_simulator_trace`. Without Web assets, `url` is empty and the MCP results are still available.

The local tools leave the connection and final state in place. Cancelling a scenario stops subsequent steps, with any in-progress device batch allowed to finish. The tools do not download a program, reset the CPU, or save a version-bound test record. Use the Web workbench for regression records tied to a saved Ladder version.

### Exposed HTTP Endpoints

- `GET /health` — Reports current process status and the `target_binding` identifier for any active simulator connection.
- `POST /connect` — Establishes a connection to the local GX Simulator2 instance and generates a fresh target binding.
- `POST /disconnect` — Gracefully disconnects from the simulator session.
- `POST /devices/read` — Reads discrete device values.
- `POST /observations/read` — Executes a structured observation plan prepared by Python Core (up to 64 devices) against the verified `target_binding`. Rejects the request if the connection target changed or disconnected. Does not write devices, alter CPU run states, or download programs.
- `POST /devices/write` — Applies a Core-prepared device plan. MCP includes `target_binding` on every write. The gateway checks the connection, route and live CPU before the first device call and acknowledges the binding and count.
- `POST /shutdown` — Safely closes simulator connections and exits the gateway process.

### Verification and Observation Model

The `/observations/read` endpoint provides a deterministic observation channel for MCP discovery and timeline sampling, completely separated from static program diagnostics. It requires an exact protocol version match, a pre-validated read plan, and active target binding validation before reading device memory.

The gateway implementation conforms to Mitsubishi Electric's MX Component specifications: GX Simulator2 relies on `UNIT_SIMULATOR2` (`0x30`), with `GetDevice` and `SetDevice` serving as the standard single-device access operations.

## Architecture and Source Mapping

- **Native Gateway Implementation:** [Program.cs](Program.cs) defines gateway HTTP routes, configuration, target constants, and COM call sequencing.
- **Request Envelope:** [native_adapters/NativeRequest.cs](../native_adapters/NativeRequest.cs) defines the serialized request contracts shared between Python Core and native helpers. Rebuild with [tools/build_simulator_gateway.ps1](../tools/build_simulator_gateway.ps1) whenever protocol structures are updated.
- **Device Policy and Plan Preparation:** [src/plc/device_policy.py](../src/plc/device_policy.py) enforces device access rules, read limits, and stimulus safety.
- **Physical Device Reading:** For read-only inspection of physical PLCs, refer to the completely independent [hardware reader](../hardware_reader/README.md).

Architecturally, PLC domain rules, safety constraints, and observation plans are owned entirely by Python Core (`src/plc/` and `src/simulator/`). The C# gateway functions strictly as an unopinionated COM bridge and process-level isolation boundary.
