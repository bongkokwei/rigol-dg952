# rigol-dg952

PyVISA driver for the **Rigol DG952** function/arbitrary waveform generator — the
two-channel, 50 MHz member of the DG900 series. Speaks the DG900-series SCPI
command set over USB-TMC or LAN.

## Install

```bash
pip install git+https://github.com/bongkokwei/rigol-dg952.git
```

For development:

```bash
git clone https://github.com/bongkokwei/rigol-dg952.git
cd rigol-dg952
pip install -e ".[dev]" --break-system-packages
```

Requires Python 3.11+ and a VISA backend. On bench1 that is the NI-VISA install;
pass `visa_library="@py"` to fall back to pyvisa-py.

For the graphical control panel, install the `gui` extra:

```bash
pip install -e ".[gui]" --break-system-packages   # adds PyQt6
```

## Finding the instrument

```python
import pyvisa
print(pyvisa.ResourceManager().list_resources())
# ('USB0::0x1AB1::0x0643::DG9A2xxxxxxxx::INSTR', ...)
```

Rigol's vendor ID is `0x1AB1`. Over LAN the address looks like
`TCPIP0::192.168.1.50::INSTR`.

## Quick start

```python
from rigol_dg952 import RigolDG952

with RigolDG952("USB0::0x1AB1::0x0643::DG9A2xxxxxxxx::INSTR") as dg:
    print(dg.identify())

    dg.ch1.set_load_ohm("INF")            # driving a 1 Mohm scope input
    dg.ch1.apply_sine(frequency_hz=1e3, amplitude_vpp=2.0)
    dg.ch1.output_on()

    dg.raise_on_error()                    # surface anything the DG952 rejected
```

The connection opens on `open()` (or on entering the `with` block), never in the
constructor.

### Load impedance is the usual gotcha

The DG952 assumes a 50 ohm load by default. Driving a high-impedance input
without telling it so gives **double** the amplitude you asked for. Set
`set_load_ohm("INF")` for scope inputs, `set_load_ohm(50)` for a matched load.

### Two channels

```python
dg.ch1.apply_sine(frequency_hz=1e6, amplitude_vpp=1.0)
dg.ch2.apply_sine(frequency_hz=1e6, amplitude_vpp=1.0, phase_deg=90.0)
dg.ch1.align_phase()      # re-align the phase accumulators
dg.ch1.output_on()
dg.ch2.output_on()
```

`align_phase()` matters: after changing either channel's frequency, the relative
phase is undefined until the accumulators are reset.

### Arbitrary waveforms

```python
import numpy as np

t = np.linspace(0, 1, 4096, endpoint=False)
envelope = np.exp(-((t - 0.5) ** 2) / (2 * 0.05 ** 2))   # Gaussian pulse

dg.ch1.upload_arbitrary(envelope)          # scaled to full DAC range
dg.ch1.apply_arbitrary(frequency_hz=1e3, amplitude_vpp=1.0)
dg.ch1.output_on()
```

Samples set the *shape* only. Vertical scale comes from the channel amplitude
and offset, playback rate from the channel frequency. Volatile memory holds up
to 16384 points. Pass `normalise=False` to send values through unchanged, in
which case they must already lie within -1.0 to +1.0.

### Modulation, sweep, burst

```python
# 80% AM at 100 Hz on a 1 MHz carrier
dg.ch1.apply_sine(frequency_hz=1e6, amplitude_vpp=1.0)
dg.ch1.configure_am(depth_pct=80.0, modulating_frequency_hz=100.0)
# configure_am switches modulation on itself — the DG952 will not take the
# depth otherwise. set_modulation(False) stops it again.

# 1 kHz to 100 kHz logarithmic sweep over 500 ms
dg.ch2.configure_sweep(
    start_frequency_hz=1e3,
    stop_frequency_hz=1e5,
    sweep_time_s=0.5,
    spacing="log",
)
dg.ch2.set_sweep(True)

# five-cycle bursts, triggered manually
dg.ch1.configure_burst(cycles=5, trigger_source="manual")
dg.ch1.set_burst(True)
dg.ch1.trigger_burst()
```

#### Frequency ceilings differ by shape

The 50 MHz on the box is the *sine* limit. Per the DG900 User's Guide (2-4), the
DG952's other shapes stop much earlier:

| Sine | Square | Ramp | Pulse |
|---|---|---|---|
| 50 MHz | 15 MHz | **1.5 MHz** | 15 MHz |

Ask for more and the instrument silently clamps to the ceiling rather than
erroring, so a ramp requested at 2 MHz comes out at 1.5 MHz.

#### Burst type constrains the trigger source

Table 2-3 of the User's Guide: gated burst runs from an **external** trigger
only, and infinite burst from **external or manual** — neither can free-run on
the internal trigger. `configure_burst` rejects the impossible combinations.
Burst count is also capped at 500,000 on the internal trigger, against
1,000,000 on external or manual.

#### Burst and start phase

`configure_burst` only sends `:BURSt:PHASe` when you pass `phase_deg`. It used
to send `0` unconditionally, which silently reset any phase set earlier by
`apply_ramp` or `set_phase_deg`.

A DG952 on firmware 00.02.06 **accepts** `:SOURce<n>:BURSt:PHASe`, so it is not
the DG900 Pro extension it was once assumed to be. It accepts `:SOURce<n>:PHASe`
too. Which one actually governs the burst start phase is still unsettled —
accepting a command is not the same as acting on it, and that needs a scope to
answer, not the error queue.

`configure_sweep` and `configure_burst` set parameters without starting the
mode — call `set_sweep` or `set_burst` for that. The modulation ones are the
exception: `configure_am`, `configure_fm`, `configure_pm` and `configure_fsk`
switch modulation **on** as part of configuring, because the DG952 rejects a
depth or deviation while modulation is off.

### Error handling

The DG952 answers a rejected command with silence, so a bad command shows up as
a *timeout on the next query* rather than an exception at the point of failure.
`raise_on_error()` drains the error queue and raises `RigolDG952Error` listing
whatever is in it — worth calling after a batch of configuration commands.

```python
dg.ch1.set_frequency_hz(500e6)   # beyond the DG952's 50 MHz ceiling
dg.raise_on_error()              # RigolDG952Error: -222: Data out of range
```

### Escape hatch

Anything not wrapped here is reachable directly:

```python
dg.write(":SOUR1:FUNC:SQU:DCYC 25")
print(dg.query(":SOUR1:APPL?"))
```

## API summary

`RigolDG952` — `open`, `close`, `identify`, `reset`, `clear_status`,
`wait_for_complete`, `get_error`, `raise_on_error`, `channel`, `channels`,
`all_outputs_off`, `set_beeper`, `local`, `write`, `query`, plus `ch1` / `ch2`.

`Channel` — grouped by subsystem:

| Group | Methods |
|---|---|
| One-shot | `apply_sine`, `apply_square`, `apply_ramp`, `apply_pulse`, `apply_noise`, `apply_dc`, `apply_arbitrary`, `get_applied` |
| Waveform | `set_shape`/`get_shape`, `set_frequency_hz`/`get_frequency_hz`, `set_amplitude_vpp`/`get_amplitude_vpp`, `set_offset_v`/`get_offset_v`, `set_high_level_v`/`get_high_level_v`, `set_low_level_v`/`get_low_level_v`, `set_voltage_unit`/`get_voltage_unit`, `set_phase_deg`/`get_phase_deg`, `align_phase` |
| Shape detail | `set_square_duty_cycle_pct`, `set_ramp_symmetry_pct`, `set_pulse_width_s`, `set_pulse_duty_cycle_pct`, `set_pulse_transition_s` (each with a getter) |
| Output | `output_on`, `output_off`, `set_output`/`get_output`, `set_load_ohm`/`get_load_ohm`, `set_polarity`/`get_polarity`, `set_sync`/`get_sync` |
| Arbitrary | `upload_arbitrary`, `get_arbitrary_points` |
| Modulation | `set_modulation`/`get_modulation`, `set_modulation_type`/`get_modulation_type`, `configure_am`, `configure_fm`, `configure_pm`, `configure_fsk` |
| Sweep | `configure_sweep`, `set_sweep`/`get_sweep`, `set_sweep_trigger_source`, `trigger_sweep` |
| Burst | `configure_burst`, `set_burst`/`get_burst`, `set_burst_phase_deg`/`get_burst_phase_deg`, `trigger_burst` |

Every method's docstring names the SCPI command it sends.

## Graphical control panel

```bash
rigol-dg952-gui                                      # pick the resource in the window
rigol-dg952-gui -r USB0::0x1AB1::0x0643::DG9A2::INSTR # connect on startup
rigol-dg952-gui --simulate                            # no hardware needed
```

Two channel panels side by side, each with tabs for waveform, modulation,
sweep, burst and arbitrary upload. Everything it does goes through the driver
above — the GUI contains no SCPI strings of its own, and its shape, burst-mode
and trigger menus are generated from the same tables in `utils.py` the driver
validates against, so the two cannot drift apart.

Worth knowing:

- **All instrument I/O runs on a worker thread.** PyVISA blocks, so doing it on
  the event loop would freeze the window on every edit. Widgets queue commands
  and the worker replies with state snapshots.
- **It polls once a second** and merges each reading into the panel, so the
  "Reported by instrument" box shows what the generator actually has, not what
  you typed. Turn polling off if something else is sharing the link.
- **Out-of-range values are flagged before you send them, and caught after.**
  The entry turns red when a value exceeds the documented limit for the current
  shape, and the error queue is drained after every command — the DG952 clips
  silently, so this is the only way a rejected setting shows up.
- **Only the parameters that apply are shown.** Duty cycle for square,
  symmetry for ramp, width and edge time for pulse; noise and DC lose frequency
  and phase entirely.
- **Impossible combinations cannot be selected.** Gated burst offers only the
  external trigger, and infinite burst cannot free-run, per Table 2-3 of the
  User's Guide.
- **Outputs go off when you disconnect or close the window**, and it asks first
  if an output is still live.

`--simulate` runs an in-process fake DG952 that stores state, honours the
per-shape frequency ceiling and queues an error when it clamps. It sits at the
VISA-resource boundary, so commands travel through the real driver code — handy
for trying a sequence out before touching hardware.

## Tests

```bash
pytest                  # unit tests, VISA mocked out
pytest --hw             # adds a smoke test against real hardware
```

The GUI tests run headless (`QT_QPA_PLATFORM=offscreen`, set in `conftest.py`)
and drive the widgets against the simulator, so a control's effect is checked
all the way down to the SCPI the instrument would receive.

The hardware test reads the instrument address from `DG952_RESOURCE` and skips
if it is unset. Unit tests mock at the `pyvisa.ResourceManager` boundary and
assert on the exact command strings, so they double as a record of what this
driver sends.

## Verifying against the programming guide

This driver was written against the DG900-series SCPI command set, but **without
access to a copy of the programming guide** — the DG952 manual was not in the lab
Drive folder, and Rigol's download site is not reachable from the environment
this was built in. The command strings follow DG900 conventions and the unit
tests pin them down exactly, but they have not been checked against the official
document or against hardware.

### What a real DG952 has confirmed

Probed against `DG9A252400191`, firmware `00.02.06.00.01`, over three rounds.
Most of the driver came back clean:

| Command | Verdict |
|---|---|
| `:OUTPut<n>:IMPedance` (and `:LOAD`) | both accepted |
| `:SOURce<n>:FUNCtion USER` | accepted; `ARB` is rejected, so `USER` is right |
| `:SOURce<n>:PHASe:INITiate` (and `:SYNChronise`) | both accepted |
| `:SOURce<n>:PULSe:WIDTh`, `:DCYCle`, `:TRANsition:LEADing` | accepted, with a pulse selected |
| `:SOURce<n>:FUNCtion:SQUare:DCYCle` | accepted; the `FUNCtion` leaf is required |
| `:SOURce<n>:FUNCtion:RAMP:SYMMetry` | accepted; the `FUNCtion` leaf is required |
| `:SOURce<n>:BURSt:PHASe` | accepted — not the Pro-only extension it was assumed to be |
| `:SOURce<n>:BURSt:MODE INF` | accepted; `:NCYCles INF` is not |
| `:SOURce<n>:BURSt:TRIGger` | accepted, but only with a manual source armed |
| every readback the control panel polls | accepted |

Three needed the driver changed:

| Finding | Consequence |
|---|---|
| `:SOURce<n>:DATA VOLATILE,…` rejected in **every** ASCII form; `:SOURce<n>:DATA:DAC16 VOLATILE,END,<block>` accepted | `upload_arbitrary` now sends a binary block of 16-bit DAC codes |
| `:SOURce<n>:SWEep:TRIGger` rejected even with a manual source armed; `:TRIGger<n>` accepted | `trigger_sweep` sends `:TRIGger<n>`. Burst is not symmetric — its own `:BURSt:TRIGger` does work |
| Modulation parameters rejected with `-220` while modulation is off | `configure_am`/`fm`/`pm`/`fsk` now switch modulation on before writing parameters |

Two things remain genuinely open:

* **The DAC full-scale code.** `ARB_DAC_FULL_SCALE` is 16383, matching the
  DG900's 14-bit vertical resolution, but the instrument accepted codes up to
  65535 without complaint — which proves nothing, since it reports no error for
  a code it silently masks. The error queue cannot see a waveform come out at
  the wrong height; only a scope can. If an uploaded waveform is a quarter of
  the amplitude it should be, that constant is why.
* **`:SOURce<n>:DATA:POINts?` times out**, so `get_arbitrary_points` does not
  work on this model and the panel leaves that field blank.

Method note: the first run reported the pulse commands as failures. They were
not — that run had left the channel in `USER` shape, and pulse commands are
only valid while a pulse is selected. Probe groups now carry their own setup,
and failures are classified by error code, since `-113`/`-110` (unknown header,
wrong spelling) and `-220`/`-221` (header fine, wrong value or state) mean
opposite things. Three of the four driver bugs found here were originally
masked as the other kind.

### Still to verify

Worth spot-checking against your copy of the guide before trusting on the bench,
roughly in order of how much they vary between Rigol series:

- **`ARB_DAC_FULL_SCALE`** — needs a scope, not the error queue. See above.
- **Whether `:BURSt:PHASe` and `:PHASe` differ in effect** — both are accepted,
  but which governs the burst start phase is a scope question too.
- `:SOURce<n>:APPLy:DC 1,1,<offset>` — the placeholder frequency and amplitude
  fields are accepted, but that they are *ignored* is assumed, not checked.
- `:SOURce<n>:SWEep:HTIMe:STARt` / `:STOP` — hold-time leaf names, never probed.
- `:SOURce<n>:MOD:FM`/`:PM`/`:FSKey` parameters — only the AM branch has been
  probed. The others share its shape, so they are likely fine, and likely is
  not verified.

If any differ, the fix is a one-line change in `src/rigol_dg952/driver.py` plus
the matching assertion in `tests/test_driver.py`.

## Layout

```
src/rigol_dg952/
├── __init__.py     public API
├── driver.py       RigolDG952 and Channel
├── utils.py        SCPI formatting and response parsing
└── gui/
    ├── app.py        main window and entry point
    ├── worker.py     worker thread and its GUI-thread handle
    ├── models.py     channel state, Qt-free
    ├── simulator.py  in-process fake DG952
    ├── waveforms.py  arbitrary waveform generation and file loading
    └── widgets/      connection bar, channel panel, per-feature tabs
tests/
├── conftest.py            --hw flag, mocked VISA fixtures, headless Qt
├── test_driver.py
├── test_simulator.py      the fake instrument, driven through the driver
├── test_gui_models.py     state reads
├── test_gui_waveforms.py  sample generation and file parsing
├── test_gui_widgets.py    controls, against the simulator
└── test_gui_worker.py     threading, and the assembled window
```
