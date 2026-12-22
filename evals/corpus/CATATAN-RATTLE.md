# Catatan Rattle & Persiapan Device

Ditulis: 21 Desember 2026 (Asia/Jakarta). Semua fakta di bawah diverifikasi langsung di mesin ini, kecuali yang ditandai *perkiraan*.

## TL;DR

- **Rattle** = bahasa pemrograman eksperimental dari Anthropic: mirip Rust, tapi *dependently-typed* dan kontrak/buktinya ditulis dalam **AnTT** (proof assistant mirip Agda/Lean). Repo: `anthropics/rattle` (research preview, belum diaudit keamanan, tidak menerima kontribusi).
- Repo sudah di-clone di `/home/sekuyy/project/Rattle` (commit `3237c1496`, 21 Des 2026).
- **Yang sudah siap pakai di device ini:**
  - Toolchain Rust nightly `2026-08-15` + target `x86_64-unknown-linux-musl` (terisolasi di `.dev/`, tidak mengubah sistem).
  - **AnTT berhasil dibangun** (`antt/target/release/antt`, 78 MB) dan **sudah diuji** membuktikan file demo: 14 deklarasi lolos, 0 ditolak, 0 hole (3,54 detik cold / 0,09 detik warm).
  - **Bazelisk v1.31.0 + Bazel 9.3.1** siap (`bazel version` dari dalam `rattle/`).
  - Skrip aktivasi `rattle-env.sh`, cache Cargo/AntT/Bazel di `.dev/`, dan proyek latihan `.dev/antt-demo/`.
- **Yang belum bisa:** **compiler Rattle (`build/rattle`) belum ada di device ini**. Stage 0 (plumbing + build AnTT musl) sudah terbukti jalan, tetapi stage 1–5 butuh 4–6 jam di 12 core/32 GiB RAM; mesin ini 4 core/8 thread, 7,5 GiB RAM, jadi bootstrap akan jalan dengan 1 job (≈7× lebih lama) dan berisiko OOM. Lihat bagian *Kelayakan build penuh*.
- **Preflight stage 0 bootstrap LULUS**: `build_antt` versi musl (17m 12s), `generate_sources`, dan `bootstrap/mounts/generate.sh` selesai tanpa error (total 17m 37s, exit 0). Ini memvalidasi plumbing bootstrap; stage 1–5 (bagian yang lama) belum dijalankan.

## 1. Apa itu Rattle

Definisi resmi (README repo):

> Rattle is a Rust-like, dependently-typed language.

Tiga tujuan desainnya: **correctness** (verifikasi end-to-end sampai byte executable di prosesor target), **fast compilation** (target debug build 10× lebih cepat dari Rust, incremental <100 ms), dan **fast binaries** (backend O3 self-hosted yang terverifikasi, bersaing dengan LLVM O3).

### Tiga artefak di repo

| Folder | Isi |
|---|---|
| `rattle/` | Bahasa Rattle: compiler, logic, standard library, contoh |
| `antt/` | AnTT: dependent type theory + proof assistant untuk kontrak & bukti |
| `x86-model/` | Model formal prosesor x86 dan proses Linux (Lean + AnTT) |

### Cara kerja singkat

1. Fungsi Rattle tulis kontrak `requires` / `ensures` dalam AnTT.
2. Compiler melahirkan *proof obligations* di atas **MIR** (IR compiler), lalu membuktikannya (otomatis atau dengan bukti tulisan tangan di `proofs/`).
3. MIR diturunkan ke executable Linux x86 lewat backend terverifikasi; setiap backend harus membuktikan bahwa ia mempertahankan semantik program.
4. Yang *trusted*: AnTT + toolchain Rust, frontend Rattle→MIR (surface language belum punya semantik formal), semantik MIR/x86/Linux, dan skrip shell. Lihat `rattle/docs/THREAT_MODEL.md`.

Untuk pelajaran awal, cukup ingat: **kode tanpa kontrak pun tetap dibuktikan bebas UB** (memory safety, tidak ada overflow/index liar, dll.) kecuali yang dikecualikan.

### Dua dialect

| Dialect | Cara pakai | Perilaku |
|---|---|---|
| **Rust dialect** | `#![dialect(Rust)]` atau file `.rs` | Overflow & index salah = panic; float boleh NaN; semua tipe boleh di-drop; crate default `#[unconfined]` (boleh IO). Paling mudah untuk mulai. |
| **Plain Rattle** | `.rt` tanpa dialect | Default crate `#![total]` / `#![never_panics]`; tipe linear kecuali `Drop`/`Copy`; butuh bukti untuk operator yang bisa overflow. |

Contoh dari GUIDE.md — fungsi ini dibuktikan aman tanpa kontrak apa pun di dialect Rust:

```rattle
fn normalize(word: &str) -> String {
    word.chars()
        .filter(|c| c.is_alphabetic())
        .collect::<String>()
        .to_lowercase()
}
```

### Kontrak

```rattle
#[total]
pub fn max(x: u8, y: u8) -> u8
    ensures { result ≡ specs.larger x y }
{
    if x < y { y } else { x }
}
```

- Isi klausa adalah proposisi AnTT; **tidak pernah dijalankan**.
- Nama yang tersedia: argumen fungsi, `result` (di `ensures`), `specs` (library `specs/` crate), `types` (definisi AnTT yang dihasilkan compiler), dan prelude. Import tambahan lewat `ghost { from .. use .. };`.
- Notasi: `≡` (sama), `×` (dan), `⊎` (atau), `→` (implikasi), `ℕ` (natural), `ℤ` (integer). Aplikasi fungsi tanpa tanda kurung: `specs.larger x y` = `specs::larger(x, y)`.

| Klausa/atribut | Arti |
|---|---|
| Tanpa kontrak | Tidak ada UB, tidak ada IO kecuali lewat argumen/static; *boleh* panic atau tidak berhenti. |
| `requires { P }` | Pemanggil terverifikasi harus membuktikan `P`; tidak ada cek runtime. |
| `ensures { Q }` | Jika fungsi return, `Q` berlaku. |
| `#[never_panics]` | Fungsi tidak panic. |
| `#[total]` | Tidak panic dan pasti berhenti (kecuali thread di-starvasi); tidak boleh IO karena syscall bisa blocking. |
| `#[unconfined]` | Boleh exit dan IO apa pun (mis. `println!`). |
| `#[partial]` | Opt-out dari `#![total]` crate. |
| `total_if` / `panics_only_if` | Varian kondisional (lihat REFERENCE.md). |

- **Invariant & model**: tipe bisa punya field `ghost` (hanya ada di pembuktian) dan `impl Model` — contoh `Even { n: u8, ghost even: { n % 2 ≡ 0 } }`.
- **Referensi**: untuk `&`, `x.now` = nilai yang ditunjuk; untuk `&mut`, `x.old` / `x.new`. Contoh:
  ```rattle
  pub fn push(&mut self, value: T)
      ensures { self.new ≡ self.old ++ [ value ] }
  ```
- **Proofs**: compiler menghasilkan record type (mis. `needs.max-needs`); bukti = nilai record itu. Taktik `grind_qf`, `elim`, `rw`, `omega`, dll. `?` untuk hole; `prove! { ... }` untuk fakta antara; loop pakai invariant + measure di `proofs/Invariants.antt`.
- **Axiom**: harus didaftarkan di Bazel (`axioms = ["Prim.Axiom.lem", ...]`); semua crate yang bergantung harus mencantumkan yang sama.

### Aturan bahasa yang perlu diketahui (dari GUIDE.md)

- **Operator butuh bukti**: `+ - *` (tidak overflow), `/ %` (pembagi ≠ 0, hasil tidak overflow), shift (rentang), `a[i]` (in bounds), slicing, cast `as` (muat), aritmetika float (bukan NaN). Alternatif: `wrapping_add`, `std::num::MaybeNan<f64>`, dll.
- **Tipe linear secara default**: nilai harus dikonsumsi tepat sekali; `Drop` = affine (boleh keluar scope, ada destructor), `Copy` = boleh disalin. Generic `T` linear kecuali `T: Drop`.
- **Panic = abort** (SIGILL, tanpa unwinding/destructor); stack overflow = SIGTRAP. Tidak ada `panic!` unwinding.
- **Monomorphization opsional** (seperti Swift): generic bisa di-compile sekali dengan info tipe runtime; bisa abort kalau tipe terlalu besar/bersarang/self-containing; default depth 128.
- **`str`, `[T]`, `dyn Trait` bukan tipe**: pakai pointer seperti `&str`, `&[T]`, `Box<dyn Trait>`.
- **Threads**: `Mutex` biasa boleh deadlock; `Mutex<T, Leveled>` + `#[total]` main bisa dibuktikan bebas deadlock. `JoinHandle` drop = detach; `Relaxed` atomics behave seperti acquire/release.
- **Pinning & async**: `Pin<&mut T>` = `&pin mut T`; `async` block punya klausa; closure async masih terbatas.
- **SIMD**: `Simd<T, N>`, N power-of-two ≤ 64; operator integer wrap, float boleh NaN, div integer panic di nol.
- **Trait laws**, **named impls**, **closure contracts** (`F: Unconditional`), **`unsafe`** (dibuktikan di logic, mis. separation logic), **`asm fn`** — ada, rincian di REFERENCE.md.
- **Yang belum ada**: `static mut`, `union`, `repr(packed)`, `repr(C)` di enum, `asm!`, `core::arch`, `include_bytes!`, proc macro, build script, package manager; stdlib belum lengkap; sebagian besar stdlib belum punya kontrak fungsional; FFI butuh axiom; proof generation belum lengkap untuk semua kode aman; debug info minim (tanpa line/unwind tables).

### Struktur crate Rattle

| Path | Isi |
|---|---|
| `src/` | Kode + kontrak (`.rt`), atau `.rs` untuk tanpa kontrak |
| `specs/` | Definisi AnTT untuk kontrak |
| `proofs/` | Bukti AnTT |
| `lemmas/` | Bukti yang bisa diimpor crate lain |
| `BUILD.bazel` | Rule `rattle_library` / `rattle_binary` |

Build memverifikasi semuanya; `rattle build --unproved` / `proved = False` melewati bukti (tanpa jaminan). Incremental: `bazel run //PACKAGE:NAME.dev -- --only PREFIX`. Atribut rule penting: `deps`, `proved`, `unproved`, `axioms`, `o3`, `const_eval`, `crate_edition`, `whole_program`, `profile`, `fuel`, `stack_size`, `processor`, `const_eval`, `features`, `env`, `debug_assertions`, `large`, `proof_megabytes`, `threads`. Detail: `rattle/docs/REFERENCE.md`.

## 2. AnTT singkat

AnTT = proof checker: *dependent type theory dengan sintaks mirip Agda + core Cartesian cubical*. Bukti adalah term yang ditulis sendiri.

Lima perintah inti:

```
antt check --allow-holes FILE   # kerja sehari-hari: goal & error satu file
antt check src                  # garis finish: exit 0 hanya jika tanpa hole/error
antt info FILE:LINE:COL         # apa yang ada di situ (goal hole, tipe nama)
antt type FILE NAME             # tipe sebuah definisi
antt nf FILE NAME               # bentuk normal
antt report FILE                # hasil check dalam JSON
```

- Hole `?` / `?nama`; probe `{! e !}`; `_` untuk admit.
- Output goal menampilkan konteks, `⊢` goal, dan mungkin `(computed: …)` / `(unfolded: …)`.
- Taktik penting: `grind_qf` (cari bukti dengan persamaan & aritmetika, case split), `elim` (match), `rw`, `simp`, `search`, `omega`, `cc`, `grind`, `assumption`, `first_of`. Daftar lengkap: §4.10 primer.
- `abbrev` = transparan (proof bisa lihat definisi); `unfoldable` = opaque.
- `mod`, `use`, `from`, `where`, `let`, `do`, `record`, `data`, `Σ`/`×`, `λ`.
- Tidak ada `sorry`, `postulate`, `by`, `with`, `match`, `Prop`.

Contoh definisi spec (dari GUIDE.md):

```antt
from Prim.Native.Nat use ℕ
from native.Bool use ltb
from std.Bool use cond

abbrev pub larger : ℕ → ℕ → ℕ
larger x y = cond (ltb x y) y x
```

Dokumentasi terbaik:
- `antt/docs/primer.md` — mulai di sini (ringkas, banyak contoh, ada worked project di `antt/docs/primer/`).
- `antt/docs/primer-*.md` — fine print per topik: `primer-goals.md`, `primer-tactics.md`, `primer-language.md`, `primer-pitfalls.md`, `primer-cubes.md`.
- `antt/docs/REFERENCE.md` + `skills/antt/SKILL.md` (panduan agent).
- `antt/docs/soundness-ledger.md`, `THREAT_MODEL` Rattle untuk asumsi kepercayaan.

## 3. Status device (terverifikasi)

### Mesin

| Komponen | Nilai |
|---|---|
| OS / kernel | Manjaro Linux, `7.3.9-1-MANJARO` |
| CPU | Intel Core i5-8250U, 4 core / 8 thread (logical 8), AVX2 ada |
| RAM | 7,5 GiB (`MemTotal` 7874620 kB); swap 16 GiB (7,5G zram + 8,8G NVMe) |
| Disk `/home` | 457G total, 111G bebas (76% terpakai) |
| gcc | 16.2.1 |
| Workspace | `/home/sekuyy/project/Rattle` (2,8 GB termasuk build) |

### Toolchain di `.dev/` (terisolasi, tidak menyentuh sistem)

| Item | Lokasi / status |
|---|---|
| rustup | `.dev/rustup` — 1.29.4, toolchain `nightly-2026-08-15-x86_64-unknown-linux-gnu` (rustc 1.99.0-nightly `d453bdd8f`, 2026-08-14) |
| Komponen Rust | cargo, rustc, clippy, rustfmt, std gnu + **std musl** (`x86_64-unknown-linux-musl`) |
| Cargo | `.dev/cargo` (CARGO_HOME), cache build di `antt/target` & `rattle/build/cargo` |
| Bazelisk | `.dev/bin/bazelisk` v1.31.0; wrapper `.dev/bin/bazel` |
| Bazel | **9.3.1** (dari `rattle/.bazelversion`); cache di `.dev/bazelisk` & `.dev/bazel-root` |
| AnTT | `.dev/bin/antt` → `antt/target/release/antt` (78 MB, glibc); `.dev/bin/antt-core`; versi musl untuk bootstrap di `rattle/build/cargo/release/antt` (81 MB, dibuat preflight) |
| Cache AnTT | `.dev/antt-cache` (`ANTT_CACHE_DIR`; menghindari `~/.cache/antt` yang read-only) |
| Lingkungan | `source ./rattle-env.sh` (lihat di bawah) |
| Latihan | `.dev/antt-demo/` (proyek AnTT kecil) |
| Log | `.dev/logs/` |

Isi `rattle-env.sh` mengekspor `RUSTUP_HOME`, `CARGO_HOME`, `BAZELISK_HOME`, `RATTLE_BAZEL_ROOT`, `ANTT_CACHE_DIR`, dan menambah `.dev/cargo/bin` + `.dev/bin` ke `PATH`. Ada helper `rattle-env-info`.

Contoh pemakaian:

```bash
cd /home/sekuyy/project/Rattle
source ./rattle-env.sh

# Cek AnTT
cd .dev/antt-demo
antt check --allow-holes src/Lib.antt   # lihat goal/error
antt check src                           # harus exit 0, tanpa hole
antt type src/Lib.antt todo

# Bazel (jalankan dari dalam rattle/ agar memakai 9.3.1)
cd /home/sekuyy/project/Rattle/rattle
bazel version
```

> Catatan: `bazel` wrapper memilih versi dari `.bazelversion` di direktori kerja. Jalankan dari `rattle/` supaya dapat 9.3.1. (Ralat kecil: menjalankan bazelisk dari root repo sempat mengunduh Bazel 9.4.0 ke `.dev/bazelisk`; tidak dipakai.)

### Bukti verifikasi AnTT

- Build AnTT (tanpa fat-LTO supaya hemat RAM): `cargo build --release -p antt -p antt-core --config profile.release.lto=false --config profile.release.codegen-units=16` → selesai 17 menit 11 detik, exit 0.
- `antt --version` → `antt 0.0.0 (build src-84206f36…bid-24818912…)`.
- Proyek latihan `.dev/antt-demo` mengikuti contoh dari `skills/antt/SKILL.md` (tipe `Tree`, `mirror`, `size`, `sum`, record, `⋃`, `larger`, `between`, `zero_or_suc`, dan `todo`).
- Awalnya `antt check --allow-holes src/Lib.antt` menampilkan goal yang benar:
  - `src/Lib.antt:73:19: goal ?rest in `todo``
  - konteks `a : ℕ`, `b : ℕ`, `p : a ≡ b`, goal `⊢ b + b ≡ b + b`.
  - Diselesaikan dengan `todo a b p = rw p refl`.
- `antt check src` → **14 declaration(s) admitted, 0 rejected, 0 with holes**; cold 3,54 detik, warm 0,09 detik, exit 0.
- `antt type src/Lib.antt todo` → `(a : ℕ) → (b : ℕ) → a ≡ b → a + a ≡ b + b`.
- Cache AnTT bekerja setelah `ANTT_CACHE_DIR` diset (warning read-only hilang; import tak terpakai juga sudah dibersihkan).

### Status preflight build stage 0 (bootstrap)

Preflight dijalankan dengan `.dev/logs/stage0-preflight.log`:
- Menjalankan `build_antt` (target musl, `for-musl.sh`, patch mimalloc, lockfile check) dengan `profile.release.lto=false` + `codegen-units=16`, `CARGO_BUILD_JOBS=4`, lalu `generate_sources` dan `bootstrap/mounts/generate.sh`.
- Tujuan: memvalidasi plumbing bootstrap tanpa risiko memori fat-LTO.
- **Hasil: LULUS** (exit 0, total 17m 37s; `[preflight] DONE` 11:31:29).
  - `build_antt`: selesai 17m 12s (`Finished release profile ... in 17m 12s`), menghasilkan `rattle/build/cargo/release/antt` (84.019.768 byte, musl) dengan versi `antt 0.0.0 (build src-1cdaee74…bid-fce4fd13…)`.
  - `generate_sources`: sukses, menghasilkan `rattle/build/compiler/backend/abi/tables/listings/src/lib.rt` (dengan catatan 3 native extension di `Print.antt`, normal).
  - `bootstrap/mounts/generate.sh`: sukses, mengisi `rattle/build/mounts` (assembler, assembler_theory, base, layout, limits, link, linux, listing, machine, object).
  - Puncak pemakaian RAM saat preflight: `MemAvailable` turun ke ~1 GiB, swap terpakai; tidak OOM.
- Catatan: preflight memakai `lto=false` + `codegen-units=16` (bukan fat-LTO seperti stage 0 resmi), jadi waktu/puncak memori resmi stage 0 belum diukur.

## 4. Kelayakan build Rattle penuh di device ini

**Fakta persyaratan resmi (`rattle/README.md`, `rattle/bootstrap/README.md`):**

- Bootstrapping compiler: **4–6 jam di 12 core dengan 32 GiB RAM**, butuh rustup, akses internet, Bash ≥ 4.4, GNU coreutils ≥ 8.31, dan model x86 di `../x86-model` (sudah ada di repo root).
- Menjalankan Rattle: butuh **16 GiB RAM**, ~10 GB disk, gcc, Bazelisk sebagai `bazel`.
- Test: 90 menit (verifikasi) / 45 menit (unproved) di 12 core/32 GiB/100 GB.
- Proses bootstrap: stage 0 (Cargo → AnTT musl) → stage 1 (AnTT membangun compiler Rattle pertama dari `reference/`, 76 crate) → stage 2 (self-host) → stage 3–5 (O3, dua terakhir harus byte-identical) → `build/rattle`.

**Yang terjadi di mesin ini:**

- `rattle/bootstrap/steps.sh` menghitung `JOBS = min(floor(MemAvailable / 4.3 GB), nproc)`. Total RAM 7,5 GiB → bahkan idle hanya **1 job** (butuh ≥ 8,6 GiB tersedia untuk 2 job). Di mesin 32 GiB, JOBS ≈ 7. Jadi **stage 1 saja ≈ 7× lebih lambat** dari referensi.
- *Perkiraan*: total bisa > 1 hari, plus risiko OOM di stage 1–5 karena rekomendasi RAM build 32 GiB. Swap 16 GiB memang ada, tapi build berbasis swap akan sangat lambat dan menguras disk.
- Karena itu **build penuh tidak dijalankan**; hanya preflight stage 0 yang dijalankan untuk memastikan plumbing-nya benar.

**Opsinya:**

1. **VM/cloud 32 GiB RAM, ≥12 core** (atau mesin lain yang lebih kuat): clone repo (termasuk subfolder `x86-model`), ikuti `rattle/README.md`:
   ```bash
   # di mesin kuat, dari root repo
   (cd antt && rustup target add x86_64-unknown-linux-musl)
   cd rattle && ./bootstrap.sh          # 4–6 jam
   # lalu build/rattle siap:
   ./build/rattle build --unproved ...
   ```
2. **Tunggu rilis prebuilt** — per 21 Des 2026 repo belum punya release/tag, jadi untuk saat ini belum ada binary siap unduh.
3. **Tetap latihan AnTT sekarang** (sudah jalan di device ini) sambil menyiapkan VM; begitu compiler ada, lanjut ke contoh Rattle (`rattle/examples/`, `rattle/tests/first_programs/`).

Catatan: repo juga menyediakan `bootstrap/skipped` dan `bootstrap/uncompiled` — daftar fungsi/crate yang sengaja dilewati AnTT stage (mis. `core::array::tuples`, `core::num::mul_add`, `std::thread::ending::LATE`), karena batasan AnTT/compiler saat ini, bukan karena mesin.

## 5. Peta belajar yang disarankan

1. **AnTT dulu (bisa dilakukan sekarang di device ini)**
   - Baca `antt/docs/primer.md` bagian 1–4 (konsep, loop `check`/hole/goal, deklarasi, tipe data, taktik).
   - Buka `antt/docs/primer/` — proyek contoh kecil; jalankan:
     ```bash
     cd antt/docs/primer && antt check --allow-holes src/Holes.antt
     ```
   - Latihan: `.dev/antt-demo/src/Lib.antt` — ubah/tambah lemma, pakai `antt check --allow-holes src/Lib.antt`, baca goal-nya, isi dengan `rw`/`grind_qf`/`refl`.
   - Referensi cepat: `skills/antt/SKILL.md`; pitfall: `primer-pitfalls.md` §6 (step limit, aritmetika `omega`, `grind_qf`).
2. **Rattle (baca dulu; eksekusi setelah compiler ada)**
   - `rattle/docs/GUIDE.md` → `rattle/docs/REFERENCE.md` → `rattle/docs/THREAT_MODEL.md`.
   - Lihat contoh nyata: `rattle/tests/first_programs/` (bank, game_of_life, lunar_lander, maze, rpn, dll.), `rattle/examples/` (chunks, exprc, ray_tracer, rounding, zlib), `rattle/tests/programs/` (vec, cat, counter, cancel).
   - Untuk membaca kontrak stdlib: `rattle/library/core/README.md` dan `rattle/compiler/proving/statements/README.md`.
3. **Coba tulis program Rattle** (di VM setelah compiler jadi):
   - Mulai dari `#![dialect(Rust)]` / file `.rs` (tanpa bukti), lalu tambah `requires`/`ensures` + `specs/` + `proofs/`.
   - Ikuti `tests/outside` untuk memakai Rattle dari Bazel module sendiri.

## 6. Hal yang masih terbuka / belum diverifikasi

- `build/rattle` belum dibangun (tidak praktis di mesin ini).
- Preflight stage 0 hanya memakai `lto=false`; stage 0 resmi memakai fat-LTO — waktu & puncak memori belum diukur di mesin ini.
- Stage 1–5 bootstrap belum dijalankan (76 crate AnTT + self-host + O3); hanya plumbing-nya yang sudah teruji.
- Bazel build/test Rattle belum dijalankan (butuh compiler hasil bootstrap).
- Rilis resmi/prebuilt belum ada per 21 Des 2026.

## 7. Rujukan

- Repo: https://github.com/anthropics/rattle (commit `3237c1496`)
- `README.md` (root), `rattle/README.md`, `rattle/bootstrap/README.md`, `rattle/docs/{GUIDE,REFERENCE,THREAT_MODEL}.md`
- `antt/README.md`, `antt/docs/primer.md`, `antt/docs/REFERENCE.md`
- `skills/rattle/SKILL.md`, `skills/antt/SKILL.md`
- Skrip: `rattle-env.sh`, `rattle/bootstrap.sh`, `rattle/bootstrap/steps.sh`, `rattle/bootstrap/for-musl.sh`, `rattle/reference/stage0/stage0.sh`
- Log: `.dev/logs/stage0-preflight.log`
