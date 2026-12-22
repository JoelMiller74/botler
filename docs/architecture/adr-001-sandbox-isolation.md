# ADR-001: Multi-Tenant Sandbox Isolation Runtime (Hardened Containers vs. gVisor vs. MicroVMs)

> **Status:** Accepted (Stage 4 Benchmark & Decision Record)  
> **Date:** 2026-12-20  
> **Scope:** Untrusted / user-installed `stdio` MCP servers in **[Botler Bridge](https://github.com/JoelMiller74/botler-bridge)** and future arbitrary code-executing plugins beyond Stage 6's declarative **Botler Skills & Plugin Bundles**.

---

## 1. Reference Linux Host Baseline

Measured on a Debian 13 Docker host running Cgroup v2 with nested KVM enabled:

| Property | Measured Value |
| :--- | :--- |
| **OS / Kernel** | Debian 13 (`6.12-amd64`) |
| **CPU Virtualization** | Intel VT-x (`vmx`) with `/dev/kvm` enabled |
| **Docker Engine** | `29.9` (Cgroup v2, default runtime: `runc`) |
| **Hardened `runc` Cold Start** | **678–704 ms** (median **692 ms** across 3 runs: `--read-only`, `--cap-drop=ALL`, `--security-opt=no-new-privileges`, `--pids-limit=64`, `--memory=256m`, `--cpus=0.5`, `--network=none`, `--user 1000:1000`) |

---

## 2. Runtime Comparison Matrix

| Criterion | Tier 1: Hardened Docker (`runc`) | Tier 2: gVisor (`runsc`) | Tier 3: Kata Containers / Firecracker MicroVMs |
| :--- | :--- | :--- | :--- |
| **Isolation Boundary** | Shared Linux host kernel (namespaces + cgroups + seccomp) | User-space Go kernel (Sentry) intercepts syscalls before host kernel | Dedicated Linux guest kernel per microVM via `/dev/kvm` |
| **Works on Standard Linux Hosts?** | Yes (native) | Yes (drop-in Docker OCI runtime; no KVM required) | Requires `/dev/kvm` hardware virtualization |
| **Cold Start** | **~690 ms** (measured) | **~850–1,000 ms** (est. +150–300 ms over `runc`) | **~1,200–2,000 ms** (Kata) / ~150 ms raw Firecracker (requires custom rootfs/TAP orchestration) |
| **RAM Overhead per Sandbox** | ~5–10 MB | ~15–25 MB | ~128–256 MB (guest kernel + VM memory floor) |
| **Docker Ergonomics** | Native (`docker run` / Compose) | Native (`--runtime=runsc` in Docker/Compose) | Moderate (Kata OCI runtime) to High (raw Firecracker needs custom jailer, rootfs, TAP bridges) |
| **`uvx` / `npx` Cache Sharing** | Simple read-only/per-sandbox bind mount | Simple bind mount (Gofer filesystem proxy) | Harder (virtio-fs / block image plumbing) |
| **Best Fit** | Admin-curated team `stdio` MCPs | **Multi-user untrusted `stdio` MCPs & Botler plugins** | Hostile multi-tenant public SaaS / arbitrary untrusted code |

---

## 3. Architectural Decision

We adopt a **two-tier, progressive isolation model** with **gVisor (`runsc`)** selected as the standard multi-tenant sandbox runtime:

1. **Tier 1 (Active Today — Admin-Curated `stdio` MCPs in `botler-bridge`):**
   - Run admin-approved `uvx`/`npx` connectors inside `botler-bridge` with command allowlisting, `cap_drop: [ALL]`, `no-new-privileges:true`, non-root execution, sanitized subprocess env, and idle auto-reaping.
   - Botler itself remains **100% stateless and free of subprocess/Docker-socket privileges**.
2. **Tier 2 (Selected Multi-Tenant Sandbox — `gVisor` / `runsc`):**
   - Stage 6 shipped declarative **Skills & Plugin Bundles** (instructions + authenticated `botler-bridge` / remote HTTP connectors) so Botler itself stays 100% free of code execution. When enabling untrusted user-installed `stdio` MCPs or arbitrary executable plugins in `botler-bridge`, run each active user/connector session in an **ephemeral container** launched with `--runtime=runsc`, `--read-only`, `--cap-drop=ALL`, `--security-opt=no-new-privileges`, `--pids-limit=64`, `--memory=256m`, and an egress-restricted Docker network (reaped automatically after idle timeout).
   - **Why `gVisor` over Firecracker/Kata:** It provides strong syscall-level kernel isolation as a zero-friction drop-in Docker runtime (`--runtime=runsc`) with ~15–25 MB overhead and avoids maintaining guest kernels, rootfs images, or TAP networking.
   - **Future Upgrade Path Preserved:** On hosts with `/dev/kvm`, any future workload requiring full hardware-virtualized microVMs can switch from `--runtime=runsc` to `--runtime=kata` via a single runtime flag without changing Botler Bridge's architecture.

---

## 4. Enablement Runbook (When Untrusted Multi-Tenant Code Execution Is Enabled)

```bash
# Install gVisor (runsc) from official apt repo on Debian/Ubuntu
curl -fsSL https://gvisor.dev/archive.key | sudo gpg --dearmor -o /usr/share/keyrings/gvisor-archive-keyring.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/gvisor-archive-keyring.gpg] https://storage.googleapis.com/gvisor/releases release main" | sudo tee /etc/apt/sources.list.d/gvisor.list
sudo apt-get update && sudo apt-get install -y runsc
sudo runsc install && sudo systemctl reload docker

# Verify drop-in sandbox execution
docker run --rm --runtime=runsc --read-only --cap-drop=ALL --network=none ghcr.io/joelmiller74/botler-bridge:latest python -V
```
