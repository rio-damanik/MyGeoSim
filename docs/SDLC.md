# SDLC — MyGeoSim (iOS GPS Location Simulator)

Dokumen ini menjelaskan **Software Development Life Cycle** yang dipakai untuk
merancang, membangun, menguji, dan merilis MyGeoSim — aplikasi web lokal yang
mensimulasikan lokasi GPS pada iPhone asli lewat kabel USB.

- **Versi dokumen:** 1.0
- **Status:** Aktif
- **Pemilik:** Rio Damanik (maintainer)
- **Repo:** `https://github.com/rio-damanik/MyGeoSim`
- **Produksi UI:** `https://mygeosim.vercel.app` (tanpa kontrol device)

---

## 1. Ringkasan Proyek

| Aspek         | Keterangan                                                                         |
| ------------- | ---------------------------------------------------------------------------------- |
| Produk        | MyGeoSim — simulator GPS untuk iPhone asli                                         |
| Masalah       | QA/dev butuh menguji aplikasi pada lokasi geografis tertentu tanpa berpindah fisik |
| Pengguna      | Developer mobile, QA engineer, penguji aplikasi berbasis lokasi                    |
| Platform      | Web lokal (browser) + iPhone via USB                                               |
| Stack         | Python 3.10+, Flask 3, asyncio, pymobiledevice3, Leaflet, Tailwind (CDN), SSE      |
| Batasan utama | Kontrol device **hanya** bisa dari mesin yang tersambung USB                       |
| Non-goal      | Bukan layanan cloud multi-user; tidak menyimpan data lokasi pengguna               |

### Tujuan kualitas (quality attributes)

1. **Reliability** — satu koneksi stabil; job playback tidak gagal di tengah jalan.
2. **Responsiveness** — UI tetap ringan; peta & panel tidak menutupi satu sama lain
   di semua breakpoint (desktop, tablet 820px, mobile 390px).
3. **Observability** — setiap perintah device tercatat di audit trail (JSONL).
4. **Portability** — jalan di Windows, macOS, Linux; deploy UI di Vercel.
5. **Simplicity** — tanpa build step, tanpa database, satu file frontend.

---

## 2. Model SDLC yang Dipilih

MyGeoSim memakai **Iterative & Incremental Development** dengan siklus pendek
(1–3 hari per iterasi) dan beberapa praktik dari **Agile (Kanban ringan)**:

- Backlog berupa daftar perubahan UI/feature di `CLAUDE.md` + issue repo.
- Iterasi ditutup hanya jika **QC (quality gate) lulus**.
- Tidak ada sprint ceremony formal; yang wajib adalah **verifikasi visual sebelum rilis**.

**Alasan pemilihan:**

- Tim kecil (1 maintainer) — proses berat tidak sebanding manfaat.
- Requirement bergerak cepat (redesign UI berkali-kali) — butuh loop pendek.
- Risiko utama adalah **regresi visual** dan **transport device**, bukan scope —
  cocok dengan iterasi + quality gate otomatis.

---

## 3. Fase SDLC

```
  ┌───────────┐   ┌───────────┐   ┌───────────┐   ┌───────────┐   ┌───────────┐   ┌───────────┐
  │1 Planning │──▶│2 Analysis │──▶│3  Design  │──▶│4 Implement│──▶│5 Testing/ │──▶│6 Deploy & │
  │(Backlog)  │   │(Req)      │   │(UI+Arsitek│   │(Coding)   │   │QC         │   │Maintenance│
  └───────────┘   └───────────┘   └───────────┘   └───────────┘   └───────────┘   └───────────┘
        ▲                                                                               │
        └────────────────────────── feedback / next iteration ──────────────────────────┘
```

### 3.1 Planning (Perencanaan)

**Input:** masukan pengguna, hasil QC iterasi sebelumnya, issue teknis.

**Aktivitas**

- Menyusun backlog terprioritas (P0 = blokir, P1 = harus, P2 = nice-to-have).
- Menetapkan **definition of done**: fitur jalan, QC lulus, README/panduan
  diperbarui bila ada perubahan cara pakai.

**Backlog contoh (iterasi UI redesign)**

| ID     | Item                                                    | Prioritas | Status    |
| ------ | ------------------------------------------------------- | --------- | --------- |
| UI-01  | Panel kontrol jadi floating sidebar kiri 340px          | P0        | Done      |
| UI-02  | Pisah Single Location vs GPX Replay jadi tab            | P0        | Done      |
| UI-03  | Tombol _Check iPhone Readiness_ pindah ke Device Status | P1        | Done      |
| UI-04  | Fix ikon menumpuk di input Longitude/Altitude           | P1        | Done      |
| UI-05  | Label kontras `#CBD5E1`, input/button lebih padat       | P1        | Done      |
| UI-06  | Glassmorphism dark mode (blur 12px, radius 16px)        | P1        | Done      |
| QC-01  | QA responsif 3 breakpoint + screenshot                  | P0        | Done      |
| DOC-01 | SDLC, README, panduan iPhone (HTML)                     | P1        | Done      |
| DEP-01 | Deploy otomatis setelah QC clear                        | P2        | Terjadwal |

### 3.2 Analysis (Analisis Requirement)

Requirement ditulis sebagai **user story + acceptance criteria** yang bisa
diuji manual maupun otomatis.

| Kode  | User Story                                                 | Acceptance Criteria                                                |
| ----- | ---------------------------------------------------------- | ------------------------------------------------------------------ |
| FR-1  | Sebagai user, saya ingin menyetel satu koordinat ke iPhone | `POST /api/set-location` mengembalikan sukses; Maps iPhone berubah |
| FR-2  | Sebagai user, saya ingin rute berjalan halus               | Playback dijalankan **di server**; progress via SSE                |
| FR-3  | Sebagai user, saya ingin replay track GPX                  | Upload `.gpx` → preview → replay dengan multiplier                 |
| FR-4  | Sebagai user, saya ingin status device real-time           | SSE `/api/events`, tanpa polling                                   |
| FR-5  | Sebagai user, saya ingin kembali ke GPS asli               | `POST /api/reset-location` bersih                                  |
| FR-6  | Sebagai user, saya ingin audit semua perintah              | Setiap aksi tercatat di `logs/mygeosim-audit.jsonl`                |
| NFR-1 | Panel tidak menutupi peta secara berlebihan                | Sidebar ≤ 340px; bisa collapse                                     |
| NFR-2 | Bisa dipakai di tablet & mobile                            | Toggle drawer muncul < 1024px, tidak menimpa konten                |
| NFR-3 | Aman secara default                                        | Bind `127.0.0.1`, CORS terbatas                                    |

**Out-of-scope (v1):** multi-user auth, database riwayat lokasi, aplikasi native.

### 3.3 Design (Perancangan)

**(a) Arsitektur sistem**

```
Browser (index.html)
  ├─ Leaflet map + tile switcher
  ├─ Sidebar panel (tabs: Location | GPX)
  └─ EventSource /api/events  ◀── SSE ─────────────────┐
                                                       │
Flask app.py (routes, job orchestration) ──────────────┤
        │                                              │
        ▼                                              │
device.py (LoopRunner: 1 asyncio loop di thread sendiri)
        │
        ├─ DeviceManager → DeviceSession (per UDID)
        │       ├─ iOS 16.x  : lockdown com.apple.dt.simulatelocation
        │       └─ iOS 17+   : DVT LocationSimulation via RSD tunnel
        ├─ JobRegistry (Job: progress, pause, cancel)
        └─ audit() → logs/mygeosim-audit.jsonl
```

**Keputusan desain kritis**

| #   | Keputusan                                      | Alasan                                                 | Konsekuensi                                 |
| --- | ---------------------------------------------- | ------------------------------------------------------ | ------------------------------------------- |
| D-1 | Satu asyncio loop panjang (`LoopRunner`)       | Socket lockdown/tunnel terikat ke loop pembuatnya      | Tidak boleh `asyncio.run` per request       |
| D-2 | Playback rute di server                        | Device butuh stream titik halus, bukan 1 request/titik | Butuh `JobRegistry` + cancel/pause          |
| D-3 | SSE, bukan polling                             | Status & progress low-latency, hemat request           | Vercel perlu batas `SSE_MAX_SECONDS`        |
| D-4 | Frontend satu file tanpa build step            | Setup nol, mudah dicopy                                | File besar; wajib grep, jangan baca utuh    |
| D-5 | pymobiledevice3 di-exclude di Linux serverless | Dependensi native tanpa wheel                          | Di cloud: peta & search jalan, device tidak |

**(b) Design UI/UX (hasil redesign)**

- Layout: floating sidebar kiri ~340px, auto-height, glassmorphism.
- Tab: **Single Location** dan **GPX Track Replay** terpisah.
- Tombol: hanya _Set Location_ & _Reset to Real GPS_ di panel utama;
  _Check iPhone Readiness_ di kotak **Device Status** (kanan atas).
- Token visual:

| Token             | Nilai                                             |
| ----------------- | ------------------------------------------------- |
| Panel bg          | `rgba(23, 28, 38, 0.85)`                          |
| Blur / radius     | `backdrop-filter: blur(12px)` / `16px`            |
| Border            | `1px solid rgba(148,163,184,0.12)`                |
| Label             | `#CBD5E1`, 10.5px, weight 500                     |
| Input             | tinggi 32px, radius 9px, font 12.5px              |
| Breakpoint drawer | `< 1024px` (toggle pill di `left:1rem; top:1rem`) |

**(c) Design data & kontrak API**

Semua endpoint mengembalikan JSON `{ ok: bool, ... }` atau `error_response`
dengan status HTTP sesuai. Tabel lengkap endpoint ada di `README.md`
(Backend endpoints) dan `CLAUDE.md` (peta fungsi `app.py`).

**(d) Design audit & keamanan**

- Setiap perintah device → `audit()` (waktu, UDID, aksi, koordinat).
- Bind default `127.0.0.1`; `MYGEOSIM_HOST` opt-in.
- `tunneld` (iOS 17.0–17.3) tidak pernah di-bind ke interface publik.

### 3.4 Implementation (Implementasi)

**Alur kerja**

1. Ubah kode sesuai design (minimal diff, jangan refactor di luar scope).
2. Jalankan aplikasi lokal; jangan tebak perilaku UI — lihat dengan mata.
3. Update `CLAUDE.md` bila arsitektur/perintah berubah.
4. Siapkan bukti (screenshot / output QA) untuk quality gate.

**Konvensi**

- Backend: helper `error_response()` / `unavailable_response()`; semua IO device
  lewat `device.py` (route Flask harus tipis).
- Frontend: Tailwind utility + beberapa class kustom (`glass-panel`,
  `field-input`, `tab-btn`); ikon Lucide (`lucide.createIcons()`).
- Test: `test_device.py` memakai fake device; **tanpa hardware**.

**Perintah harian**

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py      # http://127.0.0.1:5000
.\.venv\Scripts\python.exe test_device.py
```

### 3.5 Testing & QC (Quality Gate)

**Piramida pengujian MyGeoSim**

| Level                     | Apa                                              | Cara                                        | Frekuensi                     |
| ------------------------- | ------------------------------------------------ | ------------------------------------------- | ----------------------------- |
| Unit / integrasi device   | Transport lockdown & DVT, stale-channel recovery | `test_device.py` (fake iPhone)              | Setiap perubahan `device.py`  |
| API smoke                 | Semua endpoint mengembalikan JSON valid          | `curl` / script QA                          | Setiap perubahan `app.py`     |
| UI fungsional             | Tab, collapse, search, favorites, GPX            | Manual + Playwright                         | Setiap perubahan `index.html` |
| **QA visual & responsif** | Overlap, scroll, overflow, console error         | Playwright (Chromium headless) + screenshot | **Wajib sebelum rilis**       |
| Acceptance                | User story FR/NFR                                | Checklist manual di iPhone                  | Sebelum rilis                 |

**Quality gate (semua harus ✓)**

1. `test_device.py` lulus tanpa error.
2. Tidak ada `console error` / `pageerror` di browser.
3. Tidak ada elemen yang saling menimpa: toggle drawer vs tombol Set Location /
   search box / sidebar; status bar vs sidebar.
4. Tidak ada horizontal overflow (`scrollWidth <= innerWidth`).
5. Sidebar/drawer bisa digulir; tombol utama tetap terjangkau.
6. Screenshot tersimpan untuk desktop (1440×900), tablet (820×1180),
   mobile (390×844) — closed/open/scrolled.
7. README/panduan diperbarui bila cara pakai berubah.

**Script QC yang dipakai** (Playwright, ada di root repo):

- `qa_layout.mjs`, `qa_drawer.mjs`, `qa_mobile.mjs`, `qa_states.mjs` — cek tata letak & state.
- `_qa_responsive.mjs` — ukur geometri + deteksi overlap + screenshot 3 breakpoint
  (keluaran JSON: `sidebar`, `toggle`, `setLocation`, `hits`, `docOverflowX`, `errors`).
- `qa_final.mjs` — verifikasi akhir sebelum deploy.

```powershell
# jalankan server lalu QC (server berjalan di port 8765 / 5000)
node _qa_responsive.mjs
```

**Aturan bukti:** klaim "beres" hanya jika ada hasil tool yang mendukung
(exit code 0, JSON `errors: []`, atau screenshot yang benar-benar dilihat).

### 3.6 Deployment

**Dua jalur rilis**

| Jalur               | Target                       | Isi                                                                                                  | Perintah                     |
| ------------------- | ---------------------------- | ---------------------------------------------------------------------------------------------------- | ---------------------------- |
| **Lokal (full)**    | Mesin pengguna               | Semua fitur + kontrol iPhone via USB                                                                 | `python app.py`              |
| **Cloud (UI/demo)** | Vercel `mygeosim.vercel.app` | Peta, search, route planning; device control nonaktif (`pymobiledevice3` tidak ter-install di Linux) | `vercel deploy --prod --yes` |

**Prosedur rilis (setelah QC clear)**

1. QC lulus semua poin di quality gate.
2. Update `README.md` + `docs/SDLC.md` (versi/catatan perubahan).
3. Commit & push: `git add -A; git commit -m "..."; git push origin main`.
4. Deploy produksi: `vercel deploy --prod --yes`.
5. Smoke test URL produksi: halaman render, banner "Device control is
   unavailable here" muncul, peta & search jalan, tidak ada console error.
6. Catat rilis (tanggal, commit, hasil QC) di bagian changelog.

**Konfigurasi deploy** (`vercel.json`)

- `env.MYGEOSIM_SSE_MAX_SECONDS=45` — SSE ditutup sebelum function timeout,
  browser reconnect otomatis.
- `env.MYGEOSIM_CORS_ORIGINS` — whitelist origin.
- `functions.app.py.includeFiles = templates/**` — wajib, kalau tidak UI 404.

### 3.7 Maintenance & Monitoring

- **Audit trail** `logs/mygeosim-audit.jsonl` untuk investigasi perintah device.
- **Triage bug** berdasarkan area: transport (device), API (app), UI (template).
- **Upgrade** `pymobiledevice3` saat iOS baru dirilis → uji ulang `test_device.py`
  kedua transport + uji perangkat asli.
- **Bounded resources**: `JobRegistry` memangkas job selesai (`MAX_FINISHED`),
  upload GPX dibatasi, cache Nominatim dibatasi.

---

## 4. Peran & Tanggung Jawab (RACI ringkas)

| Aktivitas              | Maintainer | Reviewer/QA | Pengguna |
| ---------------------- | ---------- | ----------- | -------- |
| Planning / backlog     | R/A        | C           | C        |
| Design UI & arsitektur | R/A        | C           | I        |
| Implementasi           | R/A        | I           | —        |
| Testing & QC           | R          | A           | I        |
| Deploy                 | R/A        | C           | I        |
| Feedback iterasi       | I          | I           | R/A      |

R = Responsible, A = Accountable, C = Consulted, I = Informed.

---

## 5. Manajemen Risiko

| Risiko                                       | Dampak | Prob.  | Mitigasi                                                                         |
| -------------------------------------------- | ------ | ------ | -------------------------------------------------------------------------------- |
| Transport iOS 17 gagal (RSD tunnel)          | Tinggi | Sedang | Auto-fallback DVT↔lockdown, pesan error jelas, tunnel in-process untuk iOS 17.4+ |
| Regresi visual pada breakpoint               | Sedang | Tinggi | Quality gate screenshot + deteksi overlap otomatis                               |
| `usbmuxd` tidak jalan                        | Sedang | Sedang | Checklist di README + pesan troubleshooting                                      |
| Device control mati di cloud                 | Rendah | Pasti  | Banner jujur + dokumentasi batasan                                               |
| Kebocoran data lokasi                        | Tinggi | Rendah | Audit lokal, bind `127.0.0.1`, `.env` tidak di-commit                            |
| File `index.html` membengkak & sulit dirawat | Sedang | Sedang | Panduan grep/offset, pemisahan blok CSS per komponen                             |

---

## 6. Metrik

| Metrik                             | Target               |
| ---------------------------------- | -------------------- |
| Test device (fake iPhone)          | 100% lulus           |
| Console error saat QC              | 0                    |
| Overlap elemen UI                  | 0                    |
| Breakpoint terverifikasi           | 3 (1440 / 820 / 390) |
| Waktu QC penuh                     | ≤ 10 menit           |
| Waktu rilis dari commit → produksi | ≤ 15 menit           |

---

## 7. Changelog SDLC

| Versi | Tanggal    | Perubahan                                                     |
| ----- | ---------- | ------------------------------------------------------------- |
| 1.0   | 2026-11-29 | Dokumen awal: model SDLC, fase, quality gate, prosedur deploy |

---

## 8. Referensi

- README proyek — instalasi, fitur, endpoint, troubleshooting.
- Panduan iPhone — `docs/panduan-iphone.html`.
- `CLAUDE.md` — peta arsitektur & entry point untuk kontributor/agent.
- [pymobiledevice3](https://github.com/doronz88/pymobiledevice3)
