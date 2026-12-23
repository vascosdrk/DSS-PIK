# Kebijakan Perlindungan Kredensial & Secret Scanning (DSS-PIK)

Dokumen ini menjelaskan perlindungan ringan berbasis open-source **Gitleaks** untuk mencegah kebocoran kredensial, kata sandi basis data, session secret, maupun kunci akses API baca-saja (`dsspik_...`) ke repositori Git.

## 1. Aktivasi Hook Pre-Commit Lokal (1 Perintah)

Jalankan perintah berikut satu kali setelah melakukan `git clone`:

```bash
git config core.hooksPath .githooks
```

Setelah aktif, setiap `git commit` akan otomatis menjalankan:

```bash
gitleaks protect --staged --config=.gitleaks.toml --redact
```

Jika binary `gitleaks` belum terpasang di perangkat pengembang, hook akan menampilkan pengingat instalasi secara non-blocking agar proses pengembangan tidak terhambat.

## 2. Instalasi Gitleaks CLI

- **Windows:** `winget install Gitleaks.Gitleaks`
- **macOS:** `brew install gitleaks`
- **Linux / WSL:** Unduh binary rilis resmi dari https://github.com/gitleaks/gitleaks/releases lalu tempatkan di `/usr/local/bin/gitleaks`.

## 3. Pemindaian Manual On-Demand

Untuk memindai seluruh repositori secara lokal (dengan `--redact` agar nilai rahasia tidak pernah tercetak ke terminal):

```bash
gitleaks detect --source=. --config=.gitleaks.toml --redact
```

Untuk memindai hanya berkas yang sedang di-stage:

```bash
gitleaks protect --staged --config=.gitleaks.toml --redact
```

## 4. Aturan Operasional Wajib

- **Jangan pernah melakukan commit** terhadap berkas `.env`, `.env.production`, `.env.docker`, dump basis data, kunci SSH/TLS, atau kunci API produksi `dsspik_...`.
- Gunakan selalu templat `deploy/env/.env*.example` dengan placeholder generik untuk kebutuhan dokumentasi.
- **Integrasi CI:** Workflow GitHub Actions (`.github/workflows/gitleaks.yml`) menjalankan Gitleaks CLI open-source secara otomatis pada setiap `push` ke `main`, `pull_request`, serta pemindaian manual (`workflow_dispatch`) dengan flag `--redact`.
- **Respons Insiden:** Jika pemindaian mendeteksi kredensial yang sempat masuk riwayat commit, segera **cabut (revoke) / rotasi** kunci atau kata sandi tersebut melalui server produksi atau panel `Manajemen Data Operasional → Akses API Data`. Jangan menulis ulang riwayat Git bersama secara sepihak tanpa koordinasi tim.
