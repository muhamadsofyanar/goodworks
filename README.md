# GoodWorks · goodworks.biz.id

## 1. Siapkan GitHub
Ekstrak ZIP dan buka terminal di folder yang berisi Dockerfile. Buat repository kosong bernama goodworks di akun muhamadsofyanar. Untuk repository kosong, jalankan:

    git init -b main
    git add .
    git status --short
    git commit -m "Prepare GoodWorks for Coolify"
    git remote add origin https://github.com/muhamadsofyanar/goodworks.git
    git push -u origin main

Jika repo sudah berisi commit, clone repo tersebut, salin isi paket ke folder clone, periksa git diff, lalu commit dan push seperti biasa.

## 2. Siapkan ENV
Salin isi .env.example ke Environment Variables → Production di Coolify. Aktifkan runtime. Buat SECRET_KEY dengan python -c "import secrets;print(secrets.token_hex(32))". Simpan hasilnya secara privat dan pertahankan lintas deploy. Buat ADMIN_PASSWORD unik minimal 12 karakter. ADMIN_USERNAME dan ADMIN_PASSWORD dipakai ketika belum ada akun admin. Perubahan ENV tidak mengganti kata sandi akun lama. GITHUB_USERNAME mengisi pengaturan awal sinkronisasi repo publik.

## 3. Atur Coolify
Gunakan server Docker yang sudah terhubung ke Coolify. Di Projects buka project dan environment, pilih New Resource lalu aplikasi dari GitHub. Untuk repo privat beri GitHub App akses ke goodworks. Pilih muhamadsofyanar/goodworks, branch main, build pack Dockerfile, base directory /, Dockerfile /Dockerfile dan Ports Exposes 8000. Gunakan satu replika. Isi domain https://goodworks.biz.id dan health check HTTP GET /healthz port 8000. Di DNS penyedia domain arahkan A record @ ke IPv4 VPS. Jika ada AAAA pastikan menuju IPv6 server yang benar. Proxy perlu akses masuk pada port 80/443.

Di Persistent Storage pasang named volume ke /app/data. Simpan semua ENV lalu Deploy. Aplikasi membuat database dan mengisi konten awal pada database baru. Login di /admin/login.

## 4. Redeploy instalasi GoodWorks lama
Sebelum pindah, catat commit dan mount GoodWorks yang aktif. Cadangkan seluruh /app/data saat aplikasi berhenti agar database, berkas SQLite terkait dan uploads konsisten. Pakai volume GoodWorks yang sama, pastikan UID 10001 memiliki akses tulis dan gunakan satu instance aktif selama perpindahan. Pertahankan SECRET_KEY lama. Jika resource baru dipakai, uji dulu dengan salinan volume dan domain sementara. Hindari memasang volume asli di dua instance sekaligus.

Cek log build dan runtime, lalu /healthz, halaman Portfolio dan login admin. Periksa proyek lama serta gambar unggahan sebelum dan sesudah restart. Jika data lama hilang, periksa nama mount sebelum mulai mengisi konten. Untuk kembali, gunakan commit sebelumnya dan salinan data yang kompatibel.


## Inquiry, notifikasi, dan DP

Kelola status dan detail prospek di Admin → Inquiry. Database lama dikonversi saat startup. Inquiry lama dengan status selesai tetap selesai.

Isi tujuan notifikasi di Admin → Pengaturan. Simpan `STARSENDER_API_KEY`, `MAILKETING_API_TOKEN`, dan `TELEGRAM_BOT_TOKEN` sebagai variabel runtime Coolify untuk kanal yang digunakan. Mailketing memerlukan email pengirim dari domain terverifikasi.

Setelah penawaran disetujui, ubah status inquiry ke Deal. Buat invoice atau tautan pembayaran di Moota dan catat nominal serta URL HTTPS Moota di detail inquiry. Bagikan URL Moota ke klien. Cocokkan nominal dan transaksi di Moota sebelum mencatat referensi dan menandai lunas. Status GoodWorks diperbarui oleh admin. Pembatalan catatan di GoodWorks perlu diikuti pengelolaan tagihan di Moota.

Pemeriksaan rilis lokal menggunakan `python tests/release_checks.py` setelah memasang dependensi. Skrip menjalankan 100 pemeriksaan dengan SQLite sementara dan respons API simulasi.
