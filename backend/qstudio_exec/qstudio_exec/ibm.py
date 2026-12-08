"""IBM Quantum (Qiskit Runtime) QPU adapter.

Credentials come from the organisation's encrypted secrets (set through the
API, injected per run with ``configure``) — never from graphs or code. In
development the backend's environment is a fallback for the owner's own key;
with ``QSTUDIO_ENV=production`` (or staging) it is never read: the platform holds
no shared hardware key, and an org without its own key sees IBM as unavailable
(Phase 2.5 M3, MON-1). ``QSTUDIO_HARDWARE_ENABLED`` (off by default in production)
turns real hardware off altogether:

* ``QISKIT_IBM_TOKEN``     — API key (required for real hardware)
* ``QISKIT_IBM_INSTANCE``  — optional instance / CRN
* ``QISKIT_IBM_CHANNEL``   — optional, default ``ibm_quantum_platform``
* ``QISKIT_IBM_BACKEND``   — optional device name; otherwise the least busy device

Non-secret settings may also come from ``[qstudio.ibm]`` in ``qstudio.toml``
(``backend``, ``instance``, ``channel``, ``max_qubits``).

``QSTUDIO_IBM_FAKE_BACKEND=FakeManilaV2`` (any class in
``qiskit_ibm_runtime.fake_provider``) runs the identical code path locally on a
fake device — transpilation against its target, the Runtime Sampler, per-register counts —
so the adapter is testable without an account.

Every job goes through a ``HardwareControl`` (``hardware.py``): caps and kill switches before it is
sent, its id recorded the moment the provider accepts it, the result polled with a deadline, and
``job.cancel()`` on a cancelled run, a kill switch or a timeout.
"""

from __future__ import annotations

import qstudio_config
import tomllib
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from qstudio_build import TargetSpec
from qstudio_compile import Artifact, CompileOptions, compile_circuit

from .aer import bind
from .base import BackendUnavailable, ConditionSet, RawResult
from .estimation import basis_circuit, parity_expectation
from .hardware import HardwareControl, ProviderError, classify, disabled_reason, platform_keys_allowed

#: Where the IBM Quantum API key may be set, first wins.
TOKEN_NAMES = ("QISKIT_IBM_TOKEN", "IBM_QUANTUM_API")

SETUP = (
    "Set QISKIT_IBM_TOKEN (or IBM_QUANTUM_API; and optionally QISKIT_IBM_INSTANCE, QISKIT_IBM_BACKEND) as an org secret "
    "or in the backend's environment to enable IBM Quantum."
)
#: Production: the platform holds no IBM key; each organization brings its own.
SETUP_PRODUCTION = (
    "IBM Quantum needs this organization's own API key: an org admin stores it as the org secret QISKIT_IBM_TOKEN "
    "(Settings, Secrets). The platform does not provide a shared hardware key."
)


def _config() -> dict[str, Any]:
    path = Path.cwd() / "qstudio.toml"
    if path.is_file():
        return dict(tomllib.loads(path.read_text()).get("qstudio", {}).get("ibm", {}))
    return {}

from .estimation import physical_label  # noqa: E402  (shared with the calibrated simulator)


#: The option groups of the client-side Sampler (it has no ``resilience``).
SAMPLER_OPTION_GROUPS = frozenset({"dynamical_decoupling", "twirling"})


class IBMRuntime:
    name = "ibm_runtime"
    sdk = "qiskit"
    kind = "qpu"

    def __init__(self) -> None:
        self._device: Any = None
        self._credentials: dict[str, str] = {}
        self._usage: dict[str, Any] = {"tasks": 0, "shots": 0, "seconds": None}
        #: Session (for a whole loop) or None: jobs then go to the device directly.
        self._mode: Any = None
        self._option_notes: list[str] = []
        #: Why a loop's jobs ran outside a session (an Open-plan account), recorded with the run's results.
        self._mode_note: str | None = None
        #: (circuit id, physical label) -> (circuit, its basis circuit transpiled for the device).
        self._transpiled: dict[tuple[int, str], tuple[Any, Any]] = {}
        #: The server's side of every job (caps, kill switches, job records, deadline); the runner attaches the run's.
        self._control: HardwareControl = HardwareControl()
        self._checked_operational = False

    def attach_hardware(self, control: HardwareControl) -> None:
        """The run's hardware control (the runner calls this before any stage)."""
        self._control = control

    # -- configuration --------------------------------------------------------------
    def configure(self, credentials: dict[str, str]) -> None:
        """Per-run credentials (an org's secrets); they win over the environment."""
        if credentials != self._credentials:
            self._credentials = dict(credentials)
            self._device = None

    def _env(self, key: str, default: Any = None) -> Any:
        return self._credentials.get(key) or qstudio_config.environ.get(key) or default

    def fake_name(self) -> str | None:
        return self._env("QSTUDIO_IBM_FAKE_BACKEND") or None

    def billable(self) -> bool:
        """Real hardware (a vendor bills it); a local fake device is a simulator."""
        return self.configured() and not self.fake_name()

    def take_usage(self) -> dict[str, Any] | None:
        """Jobs, shots and (when IBM reports it) QPU seconds since the last call."""
        used, self._usage = self._usage, {"tasks": 0, "shots": 0, "seconds": None}
        if not used["tasks"]:
            return None
        return {**used, "billable": self.billable()}

    def token(self) -> str | None:
        """The IBM Quantum API key: ``QISKIT_IBM_TOKEN`` (Qiskit's own name), or ``IBM_QUANTUM_API``,
        the name the IBM Quantum Platform shows it under; per-run credentials win over the environment.

        In production (and staging) only the per-run credentials count, the org's (or project's) sealed
        secret: the backend's own environment is never read, so no org can spend a platform key."""
        sources: tuple[Any, ...] = (self._credentials, qstudio_config.environ) if platform_keys_allowed() else (self._credentials,)
        for source in sources:
            for name in TOKEN_NAMES:
                if source.get(name):
                    return source[name]
        return None

    def configured(self) -> bool:
        return bool(self.fake_name() or self.token())

    def device(self) -> Any:
        if self._device is not None:
            return self._device
        if not self.configured():
            raise BackendUnavailable(SETUP if platform_keys_allowed() else SETUP_PRODUCTION)
        fake = self.fake_name()
        if fake:
            from qiskit_ibm_runtime import fake_provider

            cls = getattr(fake_provider, fake, None)
            if cls is None:
                raise BackendUnavailable(f"unknown fake backend {fake!r} in qiskit_ibm_runtime.fake_provider")
            self._device = cls()
            return self._device
        from qiskit_ibm_runtime import QiskitRuntimeService

        reason = disabled_reason()
        if reason:
            raise BackendUnavailable(reason)
        cfg = _config()
        try:
            self._service = QiskitRuntimeService(
                channel=self._env("QISKIT_IBM_CHANNEL", cfg.get("channel", "ibm_quantum_platform")),
                token=self.token(),
                instance=self._env("QISKIT_IBM_INSTANCE", cfg.get("instance")),
            )
            name = self._env("QISKIT_IBM_BACKEND", cfg.get("backend"))
            self._device = self._service.backend(name) if name else self._service.least_busy(operational=True, simulator=False)
        except Exception as exc:  # noqa: BLE001 - IBM's own error types: an expired key, an outage, ...
            code, message = classify(exc)
            raise ProviderError(code, message) from exc
        return self._device

    def _retrieve(self, job_id: str) -> Any:
        """A job already submitted under the same idempotency key (adopted, never sent twice)."""
        service = getattr(self, "_service", None)
        if service is None:
            raise ProviderError("job_failed", f"job {job_id} was already submitted and cannot be fetched from a local fake device")
        return service.job(job_id)

    def job(self, job_id: str) -> Any:
        """A provider job by its id, with this backend's (the org's) key: the reconciler's lookup."""
        self.device()
        return self._retrieve(job_id)

    def _check_operational(self) -> None:
        """Once per device: refuse to queue jobs on a device IBM reports as not operational (maintenance)."""
        if self._checked_operational or self.fake_name():
            return
        self._checked_operational = True
        try:
            st = self.device().status()
        except ProviderError:
            raise
        except Exception as exc:  # noqa: BLE001 - the status call itself failed: an outage or an expired key
            code, message = classify(exc)
            raise ProviderError(code, message) from exc
        if not bool(getattr(st, "operational", True)):
            msg = getattr(st, "status_msg", None) or "not operational"
            raise ProviderError("maintenance", f"The IBM device {getattr(self._device, 'name', '')} is not operational ({msg}): maintenance or calibration. Try again later or pick another device.")

    def _run_job(self, circuits: list[Any], shots: int, options: dict[str, Any] | None) -> tuple[Any, Any]:
        """One Sampler job through the hardware control: admitted (caps, kill switches), sent once with its id
        recorded at once, waited for with a deadline (cancelled at IBM on cancel, kill or timeout), then
        accounted. Returns (job, results)."""
        from qiskit_ibm_runtime.executor_sampler import Sampler

        ctl = self._control
        ticket = ctl.admit(self.name, len(circuits), shots)
        self._check_operational()
        mode = self._mode or self.device()
        job = ctl.submit(ticket, lambda: Sampler(mode=mode, options=options).run(circuits, shots=shots), self._retrieve)
        try:
            results = ctl.wait(ticket, job)
        finally:
            if ctl.billed(ticket):
                # Billed work counts even when the wait ended badly: a cancelled or failed job IBM reports time for.
                self._usage["tasks"] += 1
                self._usage["shots"] += shots * len(circuits)
                if ticket.seconds:
                    self._usage["seconds"] = (self._usage["seconds"] or 0) + float(ticket.seconds)
                self._usage.setdefault("jobs", []).append(ticket.provider_job_id)
        return job, results

    def device_status(self) -> dict[str, Any]:
        """The device's live state, from IBM: ``status()`` (operational, pending jobs, message) and the date of its
        last calibration from ``properties()`` (None when IBM has none). quantum.cloud.ibm.com/docs/en/api/
        qiskit-ibm-runtime/ibm-backend (read 2026-11-02). A local fake device says that it is one."""
        dev = self.device()
        name = str(getattr(dev, "name", "") or getattr(dev, "backend_name", ""))
        if self.fake_name():
            return {"device": name, "fake": True, "operational": True, "pending_jobs": 0, "status_msg": "local fake device (development only): a simulator, not hardware", "calibrated": None}
        st = dev.status()
        calibrated = None
        try:
            props = dev.properties()
            when = getattr(props, "last_update_date", None) if props is not None else None
            calibrated = when.isoformat() if hasattr(when, "isoformat") else (str(when) if when else None)
        except Exception:  # properties are optional; the status still stands
            calibrated = None
        return {
            "device": name,
            "fake": False,
            "operational": bool(getattr(st, "operational", False)),
            "pending_jobs": int(getattr(st, "pending_jobs", 0) or 0),
            "status_msg": getattr(st, "status_msg", None),
            "calibrated": calibrated,
        }

    # -- Backend protocol -------------------------------------------------------------
    def target(self) -> TargetSpec:
        if not self.fake_name() and (reason := disabled_reason()):
            return TargetSpec(self.name, self.kind, 0, available=False, unavailable_reason=reason)
        if not self.configured():
            return TargetSpec(self.name, self.kind, 0, available=False, unavailable_reason=SETUP if platform_keys_allowed() else SETUP_PRODUCTION, missing_secrets=("QISKIT_IBM_TOKEN",))
        if self.fake_name():  # local: cheap to inspect
            dev = self.device()
            coupling = tuple(tuple(e) for e in dev.coupling_map) if dev.coupling_map else None
            return TargetSpec(
                self.name, self.kind, int(dev.num_qubits), tuple(sorted(dev.operation_names)), coupling,
                supports_statevector=False, supports_mid_circuit_measure=True,
            )
        # Real hardware: do not hit the network just to list backends.
        max_q = int(qstudio_config.environ.get("QISKIT_IBM_MAX_QUBITS", _config().get("max_qubits", 127)))
        return TargetSpec(self.name, self.kind, max_q, supports_statevector=False, supports_mid_circuit_measure=True)

    def requirements(self) -> ConditionSet:
        return ConditionSet(shots=4000, noise=None, optimization_level=2, credentials_required=True, max_qubits=self.target().max_qubits)

    def compile_options(self, conditions: ConditionSet) -> CompileOptions:
        return CompileOptions(optimization_level=conditions.optimization_level, seed=conditions.seed, backend=self.device())

    @staticmethod
    def sampler_options(conditions: ConditionSet, circuits: list[Any]) -> tuple[dict[str, Any] | None, list[str]]:
        """The ``SamplerOptions`` to pass, and notes on what was left out.

        Only the groups the client-side Sampler has (``dynamical_decoupling``, ``twirling``);
        anything else is refused. The provider refuses DD on circuits with control flow, so for
        those DD is left out (and said so) rather than failing the run.
        """
        opts = conditions.provider_options
        if not opts:
            return None, []
        unknown = sorted(set(opts) - SAMPLER_OPTION_GROUPS)
        if unknown:
            raise ValueError(f"provider_options: {', '.join(unknown)} is not a Sampler option group (allowed: {', '.join(sorted(SAMPLER_OPTION_GROUPS))})")
        out = {k: dict(v) for k, v in opts.items()}
        notes = []
        if (out.get("dynamical_decoupling") or {}).get("enable") and any(c.has_control_flow_op() for c in circuits):
            out["dynamical_decoupling"]["enable"] = False
            notes.append("dynamical decoupling left out: the provider does not support it on circuits with control flow")
        return out, notes

    def _sample(self, circuit: Any, shots: int, conditions: ConditionSet | None = None) -> Any:
        # The client-side Sampler (qiskit-ibm-runtime >= 0.50; SamplerV2 is deprecated).
        options, self._option_notes = self.sampler_options(conditions, [circuit]) if conditions else (None, [])
        job, results = self._run_job([circuit], shots, options)
        return job, results[0].data

    def _options_meta(self, conditions: ConditionSet) -> dict[str, Any]:
        """What the run's metadata records about provider options: what was asked, and what was left out."""
        out: dict[str, Any] = {"execution_mode_note": self._mode_note} if self._mode_note else {}
        if not conditions.provider_options:
            return out
        return {**out, "provider_options": conditions.provider_options, **({"provider_option_notes": list(self._option_notes)} if self._option_notes else {})}

    def run(self, artifact: Artifact, conditions: ConditionSet, bindings: dict[str, list[float]]) -> RawResult:
        if conditions.noise:
            raise ValueError("QPU runs use the device's own noise; clear the noise setting")
        circuit = bind(artifact.native, bindings)
        if not circuit.cregs:
            raise ValueError(f"stage {artifact.stage_id} has no measurements; QPUs only return samples")
        job, data = self._sample(circuit, int(conditions.shots), conditions)
        counts = {reg.name: dict(sorted(getattr(data, reg.name).get_counts().items())) for reg in circuit.cregs}
        meta: dict[str, Any] = {"device": self.device().name, **self._options_meta(conditions)}
        job_id = getattr(job, "job_id", None)
        if callable(job_id):
            meta["job_id"] = job_id()
        return RawResult(counts=counts, shots=conditions.shots, metadata=meta)

    def run_batch(self, artifact: Artifact, conditions: ConditionSet, bindings: list[dict[str, list[float]]]) -> list[RawResult]:
        """Several parameter points as one Sampler job (one queue wait, not one per point)."""
        if conditions.noise:
            raise ValueError("QPU runs use the device's own noise; clear the noise setting")
        circuits = [bind(artifact.native, b) for b in bindings]
        if circuits and not circuits[0].cregs:
            raise ValueError(f"stage {artifact.stage_id} has no measurements; QPUs only return samples")
        shots = int(conditions.shots)
        options, self._option_notes = self.sampler_options(conditions, circuits)
        job, results = self._run_job(circuits, shots, options)
        meta: dict[str, Any] = {"device": self.device().name, "batched": len(circuits), **self._options_meta(conditions)}
        job_id = getattr(job, "job_id", None)
        if callable(job_id):
            meta["job_id"] = job_id()
        out = []
        for circuit, pub in zip(circuits, results, strict=True):
            counts = {reg.name: dict(sorted(getattr(pub.data, reg.name).get_counts().items())) for reg in circuit.cregs}
            out.append(RawResult(counts=counts, shots=conditions.shots, metadata=dict(meta)))
        return out

    def expectation(self, artifact: Artifact, observables: list[str], bindings: dict[str, list[float]], conditions: ConditionSet) -> list[float]:
        out: list[float] = []
        for label in observables:
            phys = physical_label(artifact.native, label)
            if set(phys) <= {"I"}:
                out.append(1.0)
                continue
            # Transpile each measurement basis once, with its parameters symbolic; a loop's
            # iterations then only bind values (no re-transpiling on every step).
            key = (id(artifact.native), phys)
            hit = self._transpiled.get(key)
            if hit is None or hit[0] is not artifact.native:
                basis = basis_circuit(artifact.native, phys)
                hit = (artifact.native, compile_circuit(basis, CompileOptions(optimization_level=1, seed=conditions.seed, backend=self.device())).circuit)
                self._transpiled[key] = hit
            _job, data = self._sample(bind(hit[1], bindings), int(conditions.shots), conditions)
            out.append(parity_expectation(dict(data.obs.get_counts()), phys))
        return out

    @contextmanager
    def loop_session(self) -> Iterator[None]:
        """One IBM Runtime session for a whole variational loop (jobs queue once, not per iteration)."""
        from qiskit_ibm_runtime import Batch, Session

        mode, self._mode_note = None, None
        for kind in (Session, Batch):  # the Open plan refuses sessions; a batch, then single jobs, still run
            try:
                mode = kind(backend=self.device())
                break
            except Exception as exc:  # noqa: BLE001 - IBM refuses with its own error types
                if kind is Batch:
                    self._mode_note = f"IBM refused a batch too ({str(exc)[:120]}); each iteration is its own job."
                else:
                    self._mode_note = f"IBM refused a session for this account's plan ({str(exc)[:120]}); the loop runs in batch mode."
        self._mode = mode
        try:
            yield
        finally:
            self._mode = None
            if mode is not None:
                mode.close()
