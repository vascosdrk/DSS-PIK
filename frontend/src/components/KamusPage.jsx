import React, { useState, useMemo } from 'react';
import { INSTITUTION_SHORT_NAME } from '../config';
import {
  BookOpen,
  Search,
  HelpCircle,
  ChevronDown,
  ChevronUp,
  Droplets,
  Activity,
  Compass,
} from 'lucide-react';

export default function KamusPage() {
  const [searchQuery, setSearchQuery] = useState('');
  const [activeGroupFilter, setActiveGroupFilter] = useState('ALL'); // 'ALL' | 'UMUM' | 'OPERASIONAL'
  const [expandedItems, setExpandedItems] = useState({});

  // Dua kategori utama: "Istilah Umum" & "Istilah Operasional"
  const glossaryItems = [
    // =========================================================================
    // 1. ISTILAH UMUM
    // =========================================================================
    {
      id: 'dss-pik',
      group: 'UMUM',
      groupLabel: 'Istilah Umum',
      term: 'DSS-PIK (Decision Support System Peringatan Iklim)',
      shortDesc: 'Sistem pendukung keputusan operasional BMKG untuk pemantauan dan peringatan dini iklim Kepulauan Riau.',
      content: 'DSS-PIK adalah sistem pendukung keputusan berbasis data observasi curah hujan harian, indeks SPI multi-skala, dan prakiraan iklim ECMWF multi-vintage untuk menghasilkan rekomendasi peringatan dini kekeringan meteorologis (PDKM) dan curah hujan tinggi (PDCHT) pada 57 pos pengamatan serta 80 kecamatan resmi Provinsi Kepulauan Riau.'
    },
    {
      id: 'bmkg',
      group: 'UMUM',
      groupLabel: 'Istilah Umum',
      term: 'BMKG (Badan Meteorologi, Klimatologi, dan Geofisika)',
      shortDesc: 'Lembaga pemerintah nonkementerian yang menyelenggarakan tugas di bidang meteorologi, klimatologi, kualitas udara, dan geofisika.',
      content: 'Di wilayah Kepulauan Riau, layanan operasional peringatan dini iklim diselenggarakan oleh BMKG Stasiun Meteorologi Kelas II Raja Haji Fisabilillah Tanjungpinang sebagai unit pelaksana teknis resmi.'
    },
    {
      id: 'data-center',
      group: 'UMUM',
      groupLabel: 'Istilah Umum',
      term: 'Pusat Data (DSS-PIK)',
      shortDesc: 'Ruang kerja terpadu untuk input, generate, pengelolaan, dan unduhan seluruh dataset operasional DSS-PIK.',
      content: 'Pusat Data menghimpun empat modul utama: Input & Tabel Data Curah Hujan (MariaDB), Generator & Tabel Data SPI (Parquet), Input & Tabel Data Probabilitas & Deterministik ECMWF (MariaDB), serta Manajemen Data Operasional (Kelola Data, Riwayat Batch, dan Kelola Vintage). Seluruh ekspor berkas resmi dilayani dalam urutan kanonis 57 pos Kepri.'
    },
    {
      id: 'pos-pengamatan',
      group: 'UMUM',
      groupLabel: 'Istilah Umum',
      term: 'Pos Pengamatan (Pos Hujan Manual vs Stasiun ARG)',
      shortDesc: '57 titik pengamatan master di Kepulauan Riau yang terdiri atas 52 pos hujan manual dan 5 stasiun ARG.',
      content: 'Pos Hujan Manual (52 pos) menggunakan penakar tipe Observatorium (OBS) berdiameter corong 100 cm² yang dicatat secara manual setiap pukul 07.00 WS oleh pengamat pos kerja sama BMKG. Stasiun Automatic Rain Gauge / ARG (5 stasiun terdaftar pada master database: ARG Bintan Timur, ARG Tembeling, ARG Tanjung Balai Karimun, ARG Singkep, dan ARG Pulau Setokok) menggunakan sensor tipping-bucket otomatis. Stasiun ARG yang belum memiliki deret historis panjang dikecualikan dari perhitungan SPI dan dievaluasi berbasis HTH aktual untuk menjaga integritas ilmiah.'
    },
    {
      id: 'curah-hujan',
      group: 'UMUM',
      groupLabel: 'Istilah Umum',
      term: 'Curah Hujan (CH)',
      shortDesc: 'Ketinggian air hujan yang terkumpul dalam satuan milimeter (mm).',
      content: 'Curah hujan adalah ketebalan lapisan air yang jatuh di atas permukaan tanah datar seluas 1 meter persegi dengan asumsi tidak terjadi penguapan (evaporasi), peresapan (infiltrasi), maupun limpasan. 1 mm curah hujan setara dengan 1 liter air per meter persegi. Klasifikasi intensitas harian BMKG: Berawan/Kering (0.0 mm), Hujan Sangat Ringan (< 5 mm/hari), Hujan Ringan (5–20 mm/hari), Hujan Sedang (20–50 mm/hari), Hujan Lebat (50–100 mm/hari), Hujan Sangat Lebat (100–150 mm/hari), dan Hujan Ekstrem (> 150 mm/hari).'
    },
    {
      id: 'spi-umum',
      group: 'UMUM',
      groupLabel: 'Istilah Umum',
      term: 'Standardized Precipitation Index (SPI)',
      shortDesc: 'Indeks standar deviasi anomali curah hujan relatif terhadap distribusi historis jangka panjang.',
      content: 'SPI adalah indeks meteorologi probabilitas (McKee et al., 1993; standar WMO) untuk pemantauan kekeringan dan kebasahan. Nilai SPI negatif menunjukkan kondisi lebih kering dari normal klimatologis, sedangkan nilai positif menunjukkan kondisi lebih basah. Klasifikasi BMKG: Amat Sangat Basah (SPI >= +2.00), Sangat Basah (+1.50 s.d. +1.99), Agak Basah (+1.00 s.d. +1.49), Normal (-0.99 s.d. +0.99), Agak Kering (-1.49 s.d. -1.00), Sangat Kering (-1.99 s.d. -1.50), dan Amat Sangat Kering (SPI <= -2.00).'
    },
    {
      id: 'ecmwf',
      group: 'UMUM',
      groupLabel: 'Istilah Umum',
      term: 'ECMWF (European Centre for Medium-Range Weather Forecasts)',
      shortDesc: 'Pusat pemodelan cuaca dan iklim numerik global yang menjadi sumber data prakiraan curah hujan DSS-PIK.',
      content: 'Keluaran model ensemble ECMWF diolah BMKG ke dalam workbook prakiraan per pos pengamatan untuk wilayah Kepulauan Riau. Setiap workbook memuat dua produk sekaligus: Prakiraan Probabilitas (%) dan Prakiraan Deterministik (mm).'
    },
    {
      id: 'prakiraan-probabilitas',
      group: 'UMUM',
      groupLabel: 'Istilah Umum',
      term: 'Prakiraan Probabilitas (%)',
      shortDesc: 'Informasi peluang kejadian curah hujan berdasarkan parameter ambang batas prakiraan ECMWF (0–100%).',
      content: 'Prakiraan Probabilitas (%) menyatakan peluang persentase (0% hingga 100%) terjadinya curah hujan di bawah atau di atas ambang batas tertentu pada resolusi Dasarian (pb20, pa150, pa200, pa300) maupun Bulanan (>300 mm, >400 mm, >500 mm). Nilai probabilitas ini digunakan sebagai faktor pemicu objektif pada Decision Engine PDKM dan PDCHT.'
    },
    {
      id: 'prakiraan-deterministik',
      group: 'UMUM',
      groupLabel: 'Istilah Umum',
      term: 'Prakiraan Deterministik (mm)',
      shortDesc: 'Nilai prakiraan curah hujan numerik dalam satuan milimeter (mm) yang bersumber dari sheet EnsMean pada workbook ECMWF.',
      content: 'Prakiraan Deterministik (mm) menyajikan estimasi kuantitatif jumlah curah hujan (dalam satuan milimeter) untuk setiap pos pengamatan dan periode target (Dasarian maupun Bulanan). Data ini dibaca otomatis dari sheet EnsMean pada workbook ECMWF yang sama dengan data Probabilitas, dan pada antarmuka pengguna DSS-PIK disajikan dengan istilah resmi "Deterministik (mm)".'
    },
    {
      id: 'dasarian',
      group: 'UMUM',
      groupLabel: 'Istilah Umum',
      term: 'Dasarian',
      shortDesc: 'Satuan periode waktu klimatologis berdurasi sekitar 10 hari (3 dasarian per bulan).',
      content: 'Dalam satu bulan kalender terbagi menjadi 3 dasarian: Dasarian I (tanggal 1–10), Dasarian II (tanggal 11–20), dan Dasarian III (tanggal 21 hingga hari terakhir bulan: 28/29, 30, atau 31). Dasarian merupakan satuan waktu standar analisis dan peringatan dini iklim operasional BMKG.'
    },
    {
      id: 'bulanan',
      group: 'UMUM',
      groupLabel: 'Istilah Umum',
      term: 'Bulanan',
      shortDesc: 'Satuan periode waktu satu bulan kalender penuh (Januari–Desember).',
      content: 'Resolusi Bulanan digunakan untuk prakiraan curah hujan akumulasi bulanan (Probabilitas >300, >400, >500 mm dan Deterministik mm) serta pemantauan anomali SPI bulanan jangka panjang.'
    },
    {
      id: 'vintage-penerbitan',
      group: 'UMUM',
      groupLabel: 'Istilah Umum',
      term: 'Vintage / Penerbitan',
      shortDesc: 'Versi penerbitan prakiraan ECMWF yang diidentifikasi berdasarkan tanggal terbit (Issue Date).',
      content: 'Satu periode target dapat memiliki beberapa versi prakiraan yang diterbitkan pada tanggal berbeda. Setiap versi tersebut disebut Vintage (Penerbitan). Penyimpanan multi-vintage memungkinkan operator melihat prakiraan terbaru maupun meninjau ulang prakiraan historis yang berlaku pada tanggal evaluasi tertentu.'
    },
    {
      id: 'pdkm-umum',
      group: 'UMUM',
      groupLabel: 'Istilah Umum',
      term: 'PDKM (Peringatan Dini Kekeringan Meteorologis)',
      shortDesc: 'Peringatan dini potensi kekeringan meteorologis berbasis evaluasi independen HTH, Probabilitas pb20, dan SPI 90D.',
      content: 'PDKM mendeteksi potensi defisit curah hujan dan kekeringan meteorologis dengan mengevaluasi tiga indikator secara independen: Hari Tanpa Hujan (HTH), Probabilitas Curah Hujan Rendah (pb20 < 20 mm), dan SPI 90D Dasarian. Status akhir PDKM menggunakan prinsip kewaspadaan tertinggi: status_pdkm = max(level_hth, level_prob, level_spi).'
    },
    {
      id: 'pdcht-umum',
      group: 'UMUM',
      groupLabel: 'Istilah Umum',
      term: 'PDCHT (Peringatan Dini Curah Hujan Tinggi)',
      shortDesc: 'Peringatan dini potensi curah hujan lebat dan ekstrem berbasis probabilitas ECMWF Dasarian (default) dan/atau Bulanan.',
      content: 'PDCHT mendeteksi potensi curah hujan tinggi yang berisiko memicu bencana hidrometeorologis basah (banjir, genangan, longsor). Pada halaman Peringatan Dini, resolusi default evaluasi adalah Dasarian (pa150, pa200, pa300) dan operator dapat mengaktifkan Bulanan (>300, >400, >500 mm) secara mandiri maupun bersamaan (multi-select). Jika keduanya aktif bersamaan, sistem menerapkan status_pdcht = max(level_dasarian, level_bulanan). Untuk peta JPG resmi PDCHT pada Generator Output, sistem menggunakan evaluasi Dasarian.'
    },
    {
      id: 'hth-umum',
      group: 'UMUM',
      groupLabel: 'Istilah Umum',
      term: 'Hari Tanpa Hujan (HTH)',
      shortDesc: 'Jumlah hari berturut-turut tanpa hujan terukur atau curah hujan < 1.0 mm.',
      content: 'Hari dengan curah hujan < 1.0 mm (termasuk 0.0 mm dan TTU) dihitung sebagai hari tanpa hujan yang menambah durasi HTH. Apabila terjadi hujan terukur >= 1.0 mm pada suatu hari, deret HTH terputus dan kembali menjadi 0 hari.'
    },
    {
      id: 'observasi-prakiraan',
      group: 'UMUM',
      groupLabel: 'Istilah Umum',
      term: 'Observasi vs Prakiraan Iklim',
      shortDesc: 'Perbedaan antara data faktual terukur di permukaan dan estimasi model numerik masa depan.',
      content: 'Data Observasi adalah hasil pengukuran fisik curah hujan di pos manual/ARG hingga tanggal cutoff. Data Prakiraan adalah estimasi model numerik ECMWF untuk periode mendatang. DSS-PIK memadukan observasi terkini dengan prakiraan untuk menghasilkan rekomendasi peringatan dini.'
    },
    {
      id: 'zom-kepri',
      group: 'UMUM',
      groupLabel: 'Istilah Umum',
      term: 'Zona Musim (ZOM)',
      shortDesc: 'Wilayah yang memiliki batas jelas antara periode musim hujan dan kemarau berdasarkan rata-rata 30 tahun.',
      content: 'Sebagian besar wilayah Kepulauan Riau tergolong wilayah Ekuatorial / Non-ZOM dengan pola hujan dwipuncak (bimodal) yang dipengaruhi oleh dinamika monsun dan konvergensi antar-tropis (ITCZ).'
    },

    // =========================================================================
    // 2. ISTILAH OPERASIONAL
    // =========================================================================
    {
      id: 'issue-date',
      group: 'OPERASIONAL',
      groupLabel: 'Istilah Operasional',
      term: 'Issue Date',
      shortDesc: 'Tanggal resmi penerbitan prakiraan ECMWF (bukan periode target).',
      content: 'Issue Date adalah tanggal ketika paket prakiraan ECMWF diterbitkan (misalnya 2026-10-19). Issue Date harus selalu dibedakan secara tegas dari Target Period (periode masa depan yang diprakirakan). Sistem membaca Issue Date secara terverifikasi dari metadata/nama berkas workbook tanpa fallback tanggal sistem.'
    },
    {
      id: 'target-period',
      group: 'OPERASIONAL',
      groupLabel: 'Istilah Operasional',
      term: 'Target Period (Periode Target)',
      shortDesc: 'Periode waktu masa depan yang menjadi sasaran prakiraan atau evaluasi peringatan dini.',
      content: 'Target Period menyatakan rentang waktu yang diprakirakan, misalnya 2026-11-das1 (Dasarian I November 2026) untuk resolusi Dasarian atau 2026-11 (November 2026) untuk resolusi Bulanan. Target Period selalu dibedakan dari Issue Date.'
    },
    {
      id: 'cutoff-evaluasi',
      group: 'OPERASIONAL',
      groupLabel: 'Istilah Operasional',
      term: 'Cutoff Evaluasi',
      shortDesc: 'Batas tanggal referensi untuk menyaring observasi dan memilih vintage prakiraan yang sah pada tanggal tersebut.',
      content: 'Pada evaluasi peringatan dini dan penelusuran historis, Cutoff Evaluasi memastikan sistem hanya menggunakan data observasi hingga tanggal batas tersebut serta memilih vintage ECMWF terbaru yang memiliki Issue Date <= Cutoff Evaluasi (tanpa mengambil penerbitan masa depan).'
    },
    {
      id: 'multi-vintage',
      group: 'OPERASIONAL',
      groupLabel: 'Istilah Operasional',
      term: 'Multi-Vintage',
      shortDesc: 'Kemampuan menyimpan dan menelusuri lebih dari satu versi penerbitan prakiraan untuk periode target yang sama.',
      content: 'Dengan arsitektur Multi-Vintage, unggahan penerbitan baru untuk periode target yang sama tidak menimpa sejarah penerbitan lama. Operator dapat membandingkan vintage aktif (terbaru) maupun vintage historis melalui filter Penerbitan (Vintage) dan Cutoff Evaluasi.'
    },
    {
      id: 'adjusted-regular-source-col',
      group: 'OPERASIONAL',
      groupLabel: 'Istilah Operasional',
      term: 'Adjusted, Regular, dan Source Column',
      shortDesc: 'Aturan prioritas pembacaan kolom Deterministik (mm) dan pencatatan nama kolom sumber asli.',
      content: '• Adjusted: Kolom pada sheet EnsMean yang header-nya mengandung kata "adjust" (case-insensitive). Apabila tersedia kolom Adjusted dan Regular untuk periode target yang sama, sistem SELALU memprioritaskan kolom Adjusted.\n' +
        '• Regular: Kolom prakiraan standar yang digunakan apabila tidak tersedia kolom Adjusted untuk periode target tersebut.\n' +
        '• Source Column: Nama header kolom asli dari workbook Excel yang disimpan utuh di database sebagai jejak audit (misalnya "Nov Adjust" atau "Nov"). Jika terdapat lebih dari satu kandidat Adjusted untuk target yang sama, sistem menandai konflik dan memblokir penyimpanan.'
    },
    {
      id: 'release-group',
      group: 'OPERASIONAL',
      groupLabel: 'Istilah Operasional',
      term: 'Release Group',
      shortDesc: 'Pengelompokan berkas dalam satu penerbitan ECMWF (Dasarian = 3 workbook; Bulanan = 1 workbook).',
      content: '• Dasarian: Satu penerbitan wajib terdiri atas 3 file workbook yang valid dengan Issue Date identik dan tanpa konflik periode target, digabung dalam satu Release Group (release_group_id). Partial release (< 3 file) ditolak saat penyimpanan.\n' +
        '• Bulanan: Satu penerbitan menggunakan 1 file workbook dengan cakupan bulan target yang dibaca secara dinamis dari header workbook.'
    },
    {
      id: 'batch-ingestion-preview-commit',
      group: 'OPERASIONAL',
      groupLabel: 'Istilah Operasional',
      term: 'Batch Ingestion, Pratinjau Data, dan Komit / Penyimpanan Data',
      shortDesc: 'Tiga pilar kendali mutu setiap sesi unggah data operasional di DSS-PIK.',
      content: '• Batch Ingestion: Satu sesi pemasukan data yang memiliki identitas unik (batch_id), hash SHA-256 berkas, nama operator, dan catatan audit.\n' +
        '• Pratinjau Data (Dry-Run): Pemeriksaan sebelum simpan yang menampilkan Issue Date, periode terdeteksi, jumlah baris baru/update/identik, status Probabilitas & Deterministik, deteksi kolom Adjust, serta peringatan.\n' +
        '• Komit / Penyimpanan Data: Eksekusi penyimpanan transaksional atomik setelah operator menyetujui pratinjau. Jika terjadi kegagalan di tengah proses, seluruh transaksi dibatalkan (rollback) agar tidak terjadi data parsial.'
    },
    {
      id: 'kelola-koreksi-pembatalan-aktifkan',
      group: 'OPERASIONAL',
      groupLabel: 'Istilah Operasional',
      term: 'Kelola Data, Koreksi Data, Pembatalan Data, dan Aktifkan Kembali',
      shortDesc: 'Standar istilah pengelolaan data operasional dan perbedaan mekanisme antar dataset.',
      content: '• Kelola Data: Menu terpadu di Manajemen Data Operasional untuk merawat data Curah Hujan, SPI, dan Prakiraan ECMWF.\n' +
        '• Koreksi Data: Memperbaiki nilai/status catatan yang keliru (misalnya koreksi angka curah hujan harian) dengan mencatat nilai lama, nilai baru, alasan, dan operator.\n' +
        '• Pembatalan Data: Menonaktifkan atau membatalkan catatan/batch yang tidak sah. Mekanisme backend berbeda sesuai karakter dataset: Curah Hujan menandai status VOID, SPI menullifikasi nilai pada skala terisolasi, Probabilitas menganulir snapshot terpilih, sedangkan Deterministik menggunakan mekanisme Soft-Void (is_voided = 1).\n' +
        '• Aktifkan Kembali: Memulihkan catatan/vintage yang sebelumnya dibatalkan (pada modul yang mendukung pemulihan/reaktivasi seperti Curah Hujan dan Deterministik) dengan tetap menyimpan jejak audit pembatalan sebelumnya.'
    },
    {
      id: 'kelola-vintage-soft-void',
      group: 'OPERASIONAL',
      groupLabel: 'Istilah Operasional',
      term: 'Kelola Vintage, Batalkan Vintage, Aktifkan Kembali Vintage, dan Soft-Void',
      shortDesc: 'Pengelolaan siklus hidup penerbitan ECMWF secara terisolasi tanpa menghapus riwayat audit.',
      content: '• Kelola Vintage: Panel untuk meninjau daftar penerbitan (vintage) Probabilitas dan Deterministik serta melakukan pembatalan atau pemulihan.\n' +
        '• Batalkan Vintage: Membatalkan penerbitan ECMWF tertentu berdasarkan Issue Date, resolusi, dan (opsional) periode target atau pos. Pembatalan vintage Deterministik terisolasi penuh dan tidak memengaruhi data Probabilitas.\n' +
        '• Aktifkan Kembali Vintage: Mengaktifkan kembali vintage Deterministik yang sebelumnya dibatalkan tanpa menimbulkan duplikasi kunci unik.\n' +
        '• Soft-Void: Mekanisme teknis internal pada tabel Deterministik yang menandai baris dengan is_voided = 1 sehingga tidak tampil di tabel aktif maupun Pusat Unduh Data, namun tetap tersimpan aman untuk jejak audit dan dapat diaktifkan kembali.'
    },
    {
      id: 'riwayat-audit-pengelolaan',
      group: 'OPERASIONAL',
      groupLabel: 'Istilah Operasional',
      term: 'Riwayat dan Audit Pengelolaan Data',
      shortDesc: 'Catatan permanen seluruh aktivitas ingestion, koreksi, pembatalan, dan pemulihan data.',
      content: 'Setiap aksi penyimpanan batch, Koreksi Data, Pembatalan Data, Batalkan Vintage, dan Aktifkan Kembali Vintage direkam otomatis beserta identitas operator, waktu (WIB), nilai lama/baru, dan alasan operasional. Catatan audit ini tidak dihapus demi akuntabilitas layanan BMKG.'
    },
    {
      id: 'pusat-unduh-format',
      group: 'OPERASIONAL',
      groupLabel: 'Istilah Operasional',
      term: 'Pusat Unduh Data & Format Berkas (CSV, XLSX, Parquet)',
      shortDesc: 'Satu pintu ekspor resmi berbasis ketersediaan data aktual beserta peran format berkas.',
      content: '• Pusat Unduh Data: Modul tunggal untuk mengekspor Curah Hujan (CH), Indeks SPI, dan Prakiraan ECMWF (Probabilitas % dan Deterministik mm). Seluruh rentang tanggal, periode target, dan daftar vintage dibaca langsung dari database aktual, serta otomatis mengecualikan data/vintage yang dibatalkan.\n' +
        '• XLSX (Microsoft Excel): Format spreadsheet dengan header dan tata letak rapi untuk pelaporan operasional.\n' +
        '• CSV (Comma-Separated Values, UTF-8): Format teks tabular standar untuk analisis statistik atau integrasi sistem lain.\n' +
        '• Parquet: Format penyimpanan kolumnar berkinerja tinggi yang digunakan sebagai penyimpanan kanonikal deret waktu Indeks SPI.'
    },
    {
      id: 'status-kelengkapan-data',
      group: 'OPERASIONAL',
      groupLabel: 'Istilah Operasional',
      term: 'Status Kelengkapan Data',
      shortDesc: 'Indikator cakupan ketersediaan data pos pengamatan dan kelengkapan parameter evaluasi.',
      content: 'Menunjukkan jumlah pos pengamatan yang memiliki data aktual terhadap total pos master (misalnya 52/52 pos manual untuk prakiraan ECMWF atau cakupan pos harian CH). Sistem tidak pernah mengisi data kosong dengan angka nol dan menampilkan status kelengkapan secara transparan.'
    },
    {
      id: 'alur-operasional-dss-pik',
      group: 'OPERASIONAL',
      groupLabel: 'Istilah Operasional',
      term: 'Ringkasan 7 Alur Operasional DSS-PIK',
      shortDesc: 'Panduan langkah ringkas input CH, input ECMWF, Generator SPI, kelola vintage, koreksi/pembatalan, ekspor, dan Generator Output.',
      content: '1. Input Data Curah Hujan (CH):\n' +
        '   Buka Pusat Data → Data Curah Hujan → Input Data CH → pilih wilayah (termasuk entri terpadu Kabupaten Bintan + Kota Tanjungpinang) → unggah file Excel & pilih periode → tinjau Pratinjau & konflik → simpan (atau gunakan Kartu Hujan untuk input harian langsung).\n\n' +
        '2. Input Data Prakiraan ECMWF:\n' +
        '   Buka Data Center → Data Probabilitas & Deterministik → Input Data ECMWF → pilih resolusi (Dasarian = 3 workbook / Bulanan = 1 workbook) → unggah berkas → tinjau ringkasan Probabilitas (%) & Deterministik (mm) beserta deteksi kolom Adjust → otorisasi & simpan atomik.\n\n' +
        '3. Generator SPI:\n' +
        '   Buka Data Center → Data SPI → Generator SPI → pilih resolusi (Harian / Dasarian / Bulanan) dan skala akumulasi (30D/90D untuk Harian & Dasarian; 1M/3M untuk Bulanan) → pratinjau → jalankan & simpan ke Parquet kanonikal.\n\n' +
        '4. Pengelolaan Vintage ECMWF:\n' +
        '   Buka Manajemen Data Operasional → Kelola Vintage ECMWF (atau tombol Kelola Vintage) → tinjau daftar penerbitan aktif/historis → Batalkan Vintage atau Aktifkan Kembali Vintage (Deterministik) disertai alasan audit.\n\n' +
        '5. Koreksi dan Pembatalan Data:\n' +
        '   Buka Manajemen Data Operasional → Kelola Data → pilih dataset (Curah Hujan, SPI, atau Prakiraan ECMWF) → lakukan Koreksi Data atau Pembatalan Data disertai alasan → pantau pada Riwayat dan Audit.\n\n' +
        '6. Ekspor Dataset melalui Pusat Unduh Data:\n' +
        '   Klik Pusat Unduh Data di kanan atas Data Center → pilih kategori (Curah Hujan, Indeks SPI, atau Prakiraan ECMWF) → sesuaikan filter aktual → pilih format XLSX atau CSV → Unduh.\n\n' +
        '7. Generator Output, Simpan Hasil, dan Peta Final:\n' +
        '   Pada halaman Peringatan Dini → klik Generator Output → tinjau atau sesuaikan status 80 kecamatan → klik Generate PDKM / Generate PDCHT (JPG) atau Generate JSON (WebGIS) → jika pratinjau JPG sudah disetujui forecaster, klik Simpan Hasil agar tersimpan sebagai Peta Final dan dapat ditinjau kembali pada mode Peta Final.'
    },
    {
      id: 'generator-output',
      group: 'OPERASIONAL',
      groupLabel: 'Istilah Operasional',
      term: 'Generator Output (Generate PDKM, Generate PDCHT, Generate JSON)',
      shortDesc: 'Tiga fungsi pembuatan keluaran resmi yang terpisah dan tidak saling memicu otomatis.',
      content: '• Generate PDKM: Menghasilkan peta resmi JPG Peringatan Dini Kekeringan Meteorologis (1653x1170 px, 80 kecamatan resmi) dalam tahap pratinjau/staging tanpa menulis ke database.\n' +
        '• Generate PDCHT: Menghasilkan peta resmi JPG Peringatan Dini Curah Hujan Tinggi berbasis evaluasi Dasarian dalam tahap pratinjau/staging tanpa menulis ke database.\n' +
        '• Generate JSON: Menghasilkan GeoJSON WebGIS polygon-fill-only mengikuti filter aktif halaman Peringatan Dini (PDKM atau PDCHT sesuai resolusi terpilih) tanpa membuat file JPG dan tanpa menyimpan otomatis ke arsip.'
    },
    {
      id: 'simpan-hasil-peta-final',
      group: 'OPERASIONAL',
      groupLabel: 'Istilah Operasional',
      term: 'Simpan Hasil & Status Final vs Pratinjau (Preview)',
      shortDesc: 'Penyimpanan eksplisit keputusan forecaster sebagai versi FINAL tanpa menghitung ulang DSS.',
      content: '• Pratinjau / Evaluasi Aktif (Belum Final): Hasil perhitungan langsung Decision Engine atau hasil generate sementara di staging yang belum disetujui untuk disimpan permanen.\n' +
        '• Simpan Hasil (FINAL): Aksi eksplisit forecaster setelah meninjau pratinjau JPG. Sistem membekukan keputusan 80 kecamatan dan arsip JPG ke database sebagai versi FINAL (v1, v2, ...) lengkap dengan identitas forecaster dan waktu simpan (WIB) tanpa menimpa versi lama maupun menghitung ulang DSS.'
    },
    {
      id: 'peta-final-daftar-kecamatan',
      group: 'OPERASIONAL',
      groupLabel: 'Istilah Operasional',
      term: 'Mode Peta (Pos Hujan vs Peta Final) & Daftar Status Kecamatan',
      shortDesc: 'Beralih antara titik 57 pos pengamatan langsung dan peta 80 kecamatan hasil FINAL tersimpan per periode.',
      content: '• Pos Hujan: Menampilkan sebaran 57 titik pos pengamatan curah hujan beserta status evaluasi aktif, panel Pos Perhatian Khusus, serta overlay opsional batas Kab/Kota, Kecamatan, dan ZOM.\n' +
        '• Peta Final: Menampilkan peta poligon 80 kecamatan resmi dari arsip FINAL yang sudah disimpan untuk periode terpilih (tanpa fallback ke evaluasi live). Panel kanan otomatis berubah menjadi Daftar Status Kecamatan yang tersinkronisasi dua arah dengan peta di sisi kiri.'
    },
    {
      id: 'json-webgis-polygon-fill',
      group: 'OPERASIONAL',
      groupLabel: 'Istilah Operasional',
      term: 'Output JSON WebGIS (Polygon Fill Only)',
      shortDesc: 'Format GeoJSON 80 kecamatan (EPSG:4326) khusus isian warna poligon tanpa layer garis batas duplikat.',
      content: 'Output JSON WebGIS memuat tepat 80 fitur Polygon/MultiPolygon kecamatan resmi Kepulauan Riau dengan atribut pewarnaan fillColor, fillOpacity, stroke: false, weight: 0, dan border_overlay: false agar tidak menimbulkan garis batas ganda pada aplikasi WebGIS penerima. Bila hasil FINAL untuk periode & konteks aktif sudah tersimpan, sistem mengembalikan snapshot FINAL tersebut tanpa menghitung ulang.'
    },
    {
      id: 'geometri-80-kecamatan',
      group: 'OPERASIONAL',
      groupLabel: 'Istilah Operasional',
      term: 'Geometri Resmi 80 Kecamatan & Pemetaan 57 Pos',
      shortDesc: 'Batas wilayah operasional turunan resmi BATASWILAYAH_KECAMATAN.gdb untuk 7 Kabupaten/Kota di Kepulauan Riau.',
      content: 'Seluruh peta JPG resmi, Peta Final, Daftar Status Kecamatan, dan Output JSON WebGIS menggunakan satu sumber geometri kanonikal berisi 80 kecamatan resmi (EPSG:4326) dari BATASWILAYAH_KECAMATAN.gdb. Sebanyak 57 pos pengamatan master dipetakan ke kecamatan masing-masing; kecamatan yang belum memiliki pos pengamatan secara otomatis berstatus Data Tidak Cukup hingga mendapat keputusan atau intervensi forecaster.'
    },
    {
      id: 'input-ch-bintan-tanjungpinang',
      group: 'OPERASIONAL',
      groupLabel: 'Istilah Operasional',
      term: 'Input Curah Hujan Terpadu (Kabupaten Bintan + Kota Tanjungpinang)',
      shortDesc: 'Pengunggahan satu berkas Excel untuk memproses 20 pos lintas Kabupaten Bintan dan Kota Tanjungpinang secara bersamaan.',
      content: 'Karena sumber data operasional curah hujan Kabupaten Bintan (16 pos) dan Kota Tanjungpinang (4 pos) berada dalam satu berkas yang sama, menu Input Data CH menyediakan satu entri gabungan "Kabupaten Bintan + Kota Tanjungpinang". Saat diproses, sistem memetakan setiap pos ke identitas administratif aslinya di MariaDB (Kab. Bintan dan Kota Tanjung Pinang tetap terpisah), memeriksa kelengkapan per wilayah, serta menjaga pencegahan duplikasi (idempoten).'
    },
    {
      id: 'pdkm-aturan',
      group: 'OPERASIONAL',
      groupLabel: 'Istilah Operasional',
      term: 'Aturan Evaluasi Independen & Ambang Batas PDKM',
      shortDesc: 'Ambang batas objektif untuk HTH, Probabilitas pb20, SPI 90D, serta formula penggabungan status_pdkm.',
      content: 'Setiap indikator kekeringan dievaluasi secara mandiri (independen):\n\n' +
        '• Indikator 1: Hari Tanpa Hujan (HTH)\n' +
        '  - HTH >= 61 hari → AWAS (Level 3)\n' +
        '  - 31 <= HTH < 61 hari → SIAGA (Level 2)\n' +
        '  - 21 <= HTH < 31 hari → WASPADA (Level 1)\n' +
        '  - HTH < 21 hari → HIJAU / NORMAL (Level 0)\n\n' +
        '• Indikator 2: Probabilitas Curah Hujan Rendah (pb20)\n' +
        '  - pb20 > 70.0% → WASPADA (Level 1; maksimum WASPADA tanpa observasi)\n' +
        '  - pb20 <= 70.0% → HIJAU / NORMAL (Level 0)\n\n' +
        '• Indikator 3: SPI 90D Dasarian (Acuan Otoritatif)\n' +
        '  - SPI <= -2.00 → AWAS (Level 3)\n' +
        '  - -2.00 < SPI <= -1.50 → SIAGA (Level 2)\n' +
        '  - -1.50 < SPI <= -1.00 → WASPADA (Level 1)\n' +
        '  - SPI > -1.00 → HIJAU / NORMAL (Level 0)\n\n' +
        '• Penggabungan: status_pdkm = max(level_hth, level_prob, level_spi).'
    },
    {
      id: 'pdcht-aturan',
      group: 'OPERASIONAL',
      groupLabel: 'Istilah Operasional',
      term: 'Aturan Evaluasi Independen & Ambang Batas PDCHT',
      shortDesc: 'Ambang probabilitas ketat lebih dari 50% (> 50.0%) untuk evaluasi Dasarian (default) dan Bulanan (opsional multi-select).',
      content: 'Setiap skala waktu PDCHT dievaluasi menggunakan ambang ketat > 50.0% (nilai tepat 50.0% tidak memicu peringatan):\n\n' +
        '• Skala Dasarian (Default Operasional & Acuan JPG Generator Output):\n' +
        '  - pa300 > 50.0% → AWAS (Level 3)\n' +
        '  - pa200 > 50.0% → SIAGA (Level 2)\n' +
        '  - pa150 > 50.0% → WASPADA (Level 1)\n\n' +
        '• Skala Bulanan (Dapat diaktifkan terpisah atau digabung bersama Dasarian):\n' +
        '  - Peluang CH Bulanan > 500 mm > 50.0% → AWAS (Level 3)\n' +
        '  - Peluang CH Bulanan > 400 mm > 50.0% → SIAGA (Level 2)\n' +
        '  - Peluang CH Bulanan > 300 mm > 50.0% → WASPADA (Level 1)\n\n' +
        '• Mode Kombinasi (Dasarian + Bulanan aktif bersamaan): status_pdcht = max(level_dasarian, level_bulanan).'
    },
    {
      id: 'sintesis-status-akhir',
      group: 'OPERASIONAL',
      groupLabel: 'Istilah Operasional',
      term: 'Prinsip Sintesis Status Akhir (Worst-Case Safety)',
      shortDesc: 'Penggabungan status_final = max(status_pdkm, status_pdcht) dengan atribusi hazard transparan.',
      content: '1. Rumus Sintesis: status_akhir = max(status_pdkm, status_pdcht).\n' +
        '2. Atribusi Ancaman: DROUGHT (jika PDKM > PDCHT), HEAVY_RAIN (jika PDCHT > PDKM), MULTI_HAZARD (jika keduanya setara > 0), atau NORMAL (jika keduanya Level 0).\n' +
        '3. Seluruh pemicu aktif dari kedua instrumen ditampilkan transparan pada rincian stasiun.'
    },
    {
      id: 'spi-peran-dasarian-bulanan',
      group: 'OPERASIONAL',
      groupLabel: 'Istilah Operasional',
      term: 'Peran Multi-Skala SPI: Harian, Dasarian, dan Bulanan',
      shortDesc: 'Urutan tampilan Harian | Dasarian | Bulanan; SPI Dasarian 90D sebagai acuan otoritatif PDKM.',
      content: '1. SPI Harian (30D & 90D — Rolling Hari): Pemantauan dinamika kebasahan/kekeringan harian secara langsung sebelum periode dasarian berakhir.\n' +
        '2. SPI Dasarian (90D Otoritatif & 30D Pendamping — Rolling Hari pada Tanggal Dasarian): SPI Dasarian 90D adalah satu-satunya skala SPI yang memicu status PDKM (Waspada, Siaga, Awas); 30D menjadi pendamping informatif jangka pendek.\n' +
        '3. SPI Bulanan (30d / 1 Bulan & 90d / 3 Bulan — Bulan Kalender): Akumulasi total curah hujan 1 dan 3 bulan kalender berturut-turut untuk analisis klimatologis jangka panjang antar-tahun.'
    },
    {
      id: 'data-parsial-incomplete',
      group: 'OPERASIONAL',
      groupLabel: 'Istilah Operasional',
      term: 'Perlakuan Data Parsial, Tidak Lengkap, & Kebijakan ARG',
      shortDesc: 'Larangan zero-fill, larangan auto-hijau, evaluasi parsial jujur, dan kebijakan 5 stasiun ARG.',
      content: '1. Larangan Zero-Fill: Data kosong (null/NaN/—) tidak pernah diubah menjadi 0.0.\n' +
        '2. Larangan Auto-Hijau: Indikator wajib yang belum lengkap tidak boleh otomatis dilabeli NORMAL/HIJAU.\n' +
        '3. Evaluasi Parsial: Jika salah satu indikator tersedia sudah melampaui ambang bahaya, peringatan tetap ditampilkan dengan catatan Evaluasi Parsial.\n' +
        '4. Status INCOMPLETE: Diberikan bila tidak ada indikator bahaya namun input utama belum lengkap.\n' +
        '5. Kebijakan ARG: 5 stasiun ARG dievaluasi murni berbasis HTH observasi; nilai SPI berstatus NULL/Tidak Tersedia dan dilarang diisi 0.00 palsu.'
    },
    {
      id: 'missing-ttu-aturan',
      group: 'OPERASIONAL',
      groupLabel: 'Istilah Operasional',
      term: 'Aturan Kontekstual Simbol HTH (-), 0, TTU (8888), dan Missing (9999)',
      shortDesc: 'Aturan interpretasi simbol "-", "0", "TTU/8888", dan "9999" secara kontekstual pada input manual maupun unggah Excel.',
      content: 'Sesuai standar normalisasi curah hujan DSS-PIK di seluruh alur unggah, Kartu Hujan, input manual, koreksi, pengolahan, dan tampilan:\n\n' +
        '• Input Manual, Kartu Hujan & Koreksi Operasional: Tanda "-" menyatakan Hari Tanpa Hujan (HTH / 0.0 mm kering), sedangkan "0", "0.0", "TTU", dan "8888" dinormalisasi menjadi status kanonis TTU (hujan tidak terukur < 0.5 mm, tersimpan 0.0 mm). Kode "9999" dicatat sebagai Missing (data hilang).\n' +
        '• Unggah Berkas Excel (Deteksi Otomatis Kontekstual): Sistem memindai konvensi simbol di dalam berkas sebelum menyimpan:\n' +
        '  1. Jika berkas memakai "-" bersama "0" → "-" = HTH (Tidak Hujan), sedangkan "0" / "TTU" / "8888" = TTU.\n' +
        '  2. Jika berkas memakai "8888" bersama "0" tanpa "-" (termasuk Spreadsheet kumulatif Lingga dan ARG) → "0" = HTH (Tidak Hujan), sedangkan "8888" / "TTU" = TTU.\n' +
        '• Dampak Hidrometeorologi: Baik HTH (0.0 mm) maupun TTU dihitung sebagai observasi sah/valid (< 1.0 mm) dan TIDAK memutus deret Hari Tanpa Hujan (HTH), sedangkan 9999 / MISSING / DAMAGED dihitung tidak lengkap dan memutus deret HTH secara konservatif.\n' +
        '• VOID & Integritas Historis: Catatan VOID dikecualikan dari analisis aktif. Aturan kontekstual berlaku untuk input, unggahan, dan koreksi baru ke depan tanpa mengubah arsip historis database secara retroaktif.'
    },
    {
      id: 'kelengkapan-pos-realtime',
      group: 'OPERASIONAL',
      groupLabel: 'Istilah Operasional',
      term: 'Kelengkapan Periode Operasi Pos Hujan (Real-Time WIB)',
      shortDesc: 'Konservasi kalender 100%: Total Hari Operasi (awal s.d. hari ini WIB) = Data Valid + Data Tidak Lengkap.',
      content: 'Pada panel Informasi Pos Hujan, metrik kelengkapan selalu dihitung dari tanggal observasi pertama yang tercatat hingga tanggal hari ini real-time (WIB / Asia/Jakarta):\n\n' +
        '• Data Terisi / Valid: Mencakup seluruh observasi sah — Hari Hujan (>= 1.0 mm), Hujan Ringan (0.1–0.9 mm), Hari Kering Terukur (0.0 mm / "-"), dan Jejak Hujan (TTU / kode 8888).\n' +
        '• Data Tidak Lengkap (Missing): HANYA mencakup hari berkode 9999/rusak/missing ditambah tanggal kalender dalam rentang operasi yang belum memiliki baris catatan hingga hari ini WIB.\n' +
        '• Konservasi Kalender: Total Hari Operasi = Data Valid + Data Tidak Lengkap (selalu tepat 100,0%).'
    },
    {
      id: 'logbook-operasional-skp',
      group: 'OPERASIONAL',
      groupLabel: 'Istilah Operasional',
      term: 'Logbook Operasional, Paraf, Force Majeure, SKP & Kode Dinas (R, AK, OBS, L, C, LN, CB)',
      shortDesc: 'Pencatatan kegiatan harian–musiman Tim API, skor ketepatan waktu, verifikasi Paraf, rekap SKP, dan jadwal dinas bulanan.',
      content: '• Logbook Operasional: Modul halaman ke-4 DSS-PIK yang menghimpun 41 kegiatan resmi Tim API (Harian, Dasarian, Bulanan, Musiman) termasuk 10 KPI Utama matriks + KPI Utama #11 Pelayanan Data (SLA <= 3 hari kalender = 100%, lintas bulan dihitung tepat berbasis hari kalender).\n' +
        '• Paraf Verifikasi: Persetujuan verifikator (default Ketua Tim) atas entri logbook, pelayanan data, kegiatan eksternal, dan inspeksi PHK secara tunggal maupun massal.\n' +
        '• Force Majeure (FM): Opsi pada status Kendala (mis. AWOS OFF / Web Error); apabila telah disetujui melalui Paraf, entri dikecualikan dari pembagi skor KPI agar penilaian kinerja tetap objektif.\n' +
        '• Kode Jadwal Dinas Resmi BMKG: R = Reguler (8 jam; Sen–Kam 07.30–16.00, Jum 07.30–16.30), AK = Analis Klimatologi (8 jam; 08.00–16.00), OBS = Dinas Observasi (8 jam, dihitung terpisah dari piket R/AK Klimat), L = Libur, C = Cuti, LN = Libur Nasional, CB = Cuti Bersama.\n' +
        '• Rekap SKP & Ekspor Excel e-Kinerja: Mengagregasi 35 baris output SKP (termasuk pengali ×6 untuk Fklim Bulanan BUL_02) lintas 12 bulan + TW1–TW4 + THN ke dalam workbook Excel 10 sheet siap e-Kinerja.'
    },
    {
      id: 'auto-backup-bulanan',
      group: 'OPERASIONAL',
      groupLabel: 'Istilah Operasional',
      term: 'Auto-Backup Bulanan Otomatis (Setiap Tanggal 7)',
      shortDesc: 'Pencadangan terjadwal otomatis setiap tanggal 7 pukul 02.00 WIB plus cadangan manual 1-klik.',
      content: 'Pada Pusat Data → Manajemen Data Operasional → Tab 5. Cadangan Data (Backup), DSS-PIK menjalankan pencadangan otomatis bulanan setiap tanggal 7 pukul 02.00 WIB (serta mendukung pembuatan cadangan manual kapan saja). Setiap arsip .ZIP berisi snapshot logis database MariaDB, aset referensi & SPI kanonis, dan keluaran Excel/JSON operasional (tanpa berkas peta JPG/GeoTIFF) beserta manifest checksum integritas.'
    },
    {
      id: 'akses-api-data-eksternal',
      group: 'OPERASIONAL',
      groupLabel: 'Istilah Operasional',
      term: 'Akses API Data Eksternal Read-Only (X-API-Key)',
      shortDesc: 'Layanan baca-saja terautentikasi kunci API untuk integrasi curah hujan ke spreadsheet, portal, atau skrip eksternal.',
      content: 'Melalui Pusat Data → Manajemen Data Operasional → Tab 6. Akses API Data, operator dapat membuat dan mencabut kunci akses baca-saja (header X-API-Key atau parameter ?api_key=) untuk mengakses daftar 57 pos serta data curah hujan (harian, dasarian, bulanan, atau akumulasi dalam format JSON/CSV) tanpa membuka akses ubah data operasional.'
    },
    {
      id: 'cara-membaca-tabel',
      group: 'OPERASIONAL',
      groupLabel: 'Istilah Operasional',
      term: 'Cara Membaca Tabel Evaluasi & Indikator Stasiun',
      shortDesc: 'Panduan menafsirkan kolom utama pada mode Tabel Evaluasi dan rincian pos pengamatan.',
      content: '1. HTH: Jumlah hari berturut-turut tanpa hujan terukur (>= 1.0 mm) hingga tanggal cutoff.\n' +
        '2. pb20: Peluang CH dasarian < 20 mm (memicu WASPADA PDKM jika > 70.0%).\n' +
        '3. SPI 90D (Otoritatif) & SPI 30D (Pendamping): Anomali kebasahan/kekeringan 90 dan 30 hari.\n' +
        '4. pa150, pa200, pa300 & Bulanan >300/>400/>500 mm: Peluang CH tinggi (memicu PDCHT jika > 50.0% sesuai resolusi yang dipilih).\n' +
        '5. Status PDKM & PDCHT: Ditampilkan terpisah sesuai bahaya aktif, serta status Data Tidak Cukup apabila parameter masukan belum lengkap.\n' +
        '6. Status Evaluasi: COMPLETE (Lengkap), PARTIAL (Parsial dengan peringatan aktif), atau INCOMPLETE (Belum lengkap).'
    },
  ];

  const toggleExpand = (id) => {
    setExpandedItems((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  const filteredItems = useMemo(() => {
    return glossaryItems.filter((item) => {
      if (activeGroupFilter !== 'ALL' && item.group !== activeGroupFilter) {
        return false;
      }
      if (searchQuery.trim()) {
        const q = searchQuery.toLowerCase().trim();
        const matchTerm = item.term.toLowerCase().includes(q);
        const matchDesc = item.shortDesc.toLowerCase().includes(q);
        const matchContent = item.content.toLowerCase().includes(q);
        if (!matchTerm && !matchDesc && !matchContent) return false;
      }
      return true;
    });
  }, [activeGroupFilter, searchQuery]);

  const umumItems = useMemo(
    () => filteredItems.filter((it) => it.group === 'UMUM'),
    [filteredItems]
  );

  const operasionalItems = useMemo(
    () => filteredItems.filter((it) => it.group === 'OPERASIONAL'),
    [filteredItems]
  );

  const panduanItems = useMemo(
    () => [
      {
        id: 'panduan-peringatan-dini',
        group: 'PANDUAN',
        groupLabel: 'Panduan DSS-PIK',
        term: '1. Halaman Peringatan Dini (Pantau — PDKM & PDCHT)',
        shortDesc: 'Pemantauan tersinkronisasi Evaluasi 57 Pos Hujan vs Keputusan Final 80 Kecamatan, peta ZOM, dan Generator Output.',
        content:
          'Langkah penggunaan:\n' +
          '• Gunakan saklar bahaya tunggal global PDKM (Kekeringan) | PDCHT (Hujan Tinggi — default Dasarian, dapat menambah Bulanan) di bagian atas: seluruh kartu KPI, peta 57 pos/80 kecamatan, Tabel Peringatan Dini, dan panel kanan otomatis tersinkronisasi.\n' +
          '• Pantau bilah 1 baris Kesiapan Rilis Dasarian (Obs CH → SPI → ECMWF → Final 80 Kec). Jika muncul lencana "Data Tertinggal", klik langsung untuk melompat ke Pusat Data → Curah Hujan.\n' +
          '• Pada peta 50:50 Kepulauan Riau, aktifkan overlay Batas Kab/Kota, Kecamatan, atau Zona Musim (ZOM) bergaris kontras tinggi, atau beralih ke "Tabel Evaluasi" dengan mode "Fokus Bahaya Aktif | Semua Kolom".\n' +
          '• Klik "Tinjau & Generate Output" pada header panel Keputusan Final 80 Kecamatan untuk meninjau rekomendasi, memuat hasil simpanan sebelumnya, lalu pilih aksi sisi kiri (Generate/Simpan PDKM, PDCHT, atau AMAN) maupun sisi kanan (Ekspor JSON SIH3 & Tabel Buletin .docx).',
      },
      {
        id: 'panduan-pusat-data',
        group: 'PANDUAN',
        groupLabel: 'Panduan DSS-PIK',
        term: '2. Halaman Pusat Data (Data — Input, Penyesuaian, Backup & API)',
        shortDesc: 'Input CH (8888=TTU), Informasi Pos real-time WIB, Generator SPI, Edit/Sesuaikan ECMWF, Auto-Backup tanggal 7, dan Akses API.',
        content:
          'Langkah penggunaan:\n' +
          '• Tab Data Curah Hujan: Unggah rekap Excel per wilayah (termasuk Bintan + Tanjungpinang) atau isi harian via Kartu Hujan (dengan peringatan hujan ekstrem >150 mm). Kode 8888/8888.0 otomatis dinormalisasi menjadi TTU. Klik "Informasi Pos" untuk memantau kelengkapan operasional real-time hingga hari ini WIB (hanya 9999 & hari kosong yang dihitung tidak lengkap).\n' +
          '• Tab Data SPI: Jalankan "Generator SPI" untuk SPI Harian, Dasarian, maupun Bulanan (termasuk mode prediksi ECMWF).\n' +
          '• Tab Data Probabilitas & Deterministik: Unggah berkas ECMWF (.mat/Excel) dan aktifkan mode "Edit / Sesuaikan" untuk koreksi non-destruktif berbasis audit trail (probabilitas BN/N/AN dilengkapi validasi total 100% dan tombol Normalisasi).\n' +
          '• Tab Manajemen Data Operasional: Kelola ringkasan penyimpanan, riwayat batch, koreksi/pembatalan data, vintage ECMWF, Tab 5 Cadangan Data (Auto-Backup Bulanan otomatis setiap tanggal 7 pukul 02.00 WIB + backup manual .ZIP), serta Tab 6 Akses API Data (kunci X-API-Key baca-saja).',
      },
      {
        id: 'panduan-operasional',
        group: 'PANDUAN',
        groupLabel: 'Panduan DSS-PIK',
        term: '3. Halaman Operasional (Tugas Harian, Dasarian & Pemetaan GIS)',
        shortDesc: 'Pelaksanaan tugas rutin harian/dasarian: alert >150 mm, kelengkapan 6 wilayah, Sifat Hujan, Verifikasi, dan Peta GIS 150 DPI.',
        content:
          'Langkah penggunaan:\n' +
          '• Sub-tab Kelengkapan & Rekap CH: Pantau rekap harian 18 pos Bintan & peringatan hujan ekstrem (>150 mm), cek kelengkapan 6 wilayah/57 pos, unduh Excel Pos Hujan Bintan serta Excel HTH Pusat 00. Kepulauan Riau HTH KEPRI.xlsx, dan buka draf Email HTH Pusat langsung melalui Gmail.\n' +
          '• Sub-tab Sifat Hujan (ASH / PSH): Lihat analisis observasi maupun prakiraan Sifat Hujan dan unduh laporan Excel.\n' +
          '• Sub-tab Verifikasi Prakiraan (CH & SH): Evaluasi matriks kontingensi CH 9×9, SH 3×3, dan rekap tahunan beserta unduhan Excel.\n' +
          '• Sub-tab Pemetaan Otomatis (GIS): Pratinjau dan unduh peta JPG 150 DPI, GeoTIFF 8-Bit, atau paket ZIP (Kepri, Per Pulau dengan garis pulau tetangga, Pulau Bintan, HTH, Harian/Kumulatif Bintan).',
      },
      {
        id: 'panduan-logbook',
        group: 'PANDUAN',
        groupLabel: 'Panduan DSS-PIK',
        term: '4. Halaman Logbook Operasional (Analitik, Matriks, Progres 2027 & SKP)',
        shortDesc: 'Pencatatan kinerja operasional Tim API, jadwal dinas bulanan, tracker Inspeksi PHK & PIC Buletin 2027, serta ekspor Excel e-Kinerja.',
        content:
          'Langkah penggunaan:\n' +
          '• Sub-tab Ringkasan: Pantau tren aktivitas 12 bulan (klik batang bulan untuk berpindah), komposisi kategori, capaian KPI Triwulan, jam dinas personel (R/AK vs OBS), progres Buletin & Inspeksi PHK 2027, serta daftar kendala operasional (klik untuk melompat ke matriks).\n' +
          '• Sub-tab Matriks Logbook: Catat 41 kegiatan (Harian, Dasarian, Bulanan, Musiman; 10 KPI Utama) dengan pengisian otomatis petugas On-Duty dari Jadwal Dinas, pratinjau skor ketepatan waktu, verifikasi Paraf tunggal/massal, opsi Force Majeure pada kendala, serta bilah "Saran dari DSS-PIK".\n' +
          '• Sub-tab Tambahan & Progres 2027: Kelola Pelayanan Data (SLA lintas bulan <= 3 hari = 100%), Koordinasi, Narasumber, Kompetensi, Tracker Inspeksi PHK 2027 (Khusus 17 Pos Bintan + 6 Rutin), dan Tracker PIC Buletin 2027 (3 milestone + sinkronisasi 1-klik ke BUL_10).\n' +
          '• Sub-tab Jadwal Dinas & SKP: Atur jadwal shift bulanan (R/AK/OBS/L/C/LN/CB) beserta pola cepat (4 AK/2 L, Reguler R, Semua OBS), tinjau Rekap 35 baris SKP (termasuk Fklim ×6), dan unduh workbook Excel 10-sheet siap e-Kinerja.',
      },
      {
        id: 'panduan-kamus',
        group: 'PANDUAN',
        groupLabel: 'Panduan DSS-PIK',
        term: '5. Halaman Kamus & Pengalih Tema (Ikon Matahari / Bulan)',
        shortDesc: 'Rujukan definisi istilah iklim/operasional, panduan lengkap 5 halaman utama DSS-PIK, serta pengalih tema Terang/Gelap.',
        content:
          'Gunakan kotak pencarian untuk menemukan arti singkatan (CH, HTH, SPI, PDKM, PDCHT, TTU/8888, 9999, ASH/PSH, Vintage, Soft-Void, Logbook, Paraf, Force Majeure, SKP, R/AK/OBS) serta aturan ambang batas resmi BMKG. Untuk berganti tema tampilan antara mode Terang dan Gelap, gunakan tombol ikon Matahari | Bulan di bilah atas atau halaman masuk.',
      },
    ].filter((item) => {
      if (activeGroupFilter !== 'ALL' && activeGroupFilter !== 'PANDUAN') return false;
      if (searchQuery.trim()) {
        const q = searchQuery.toLowerCase().trim();
        return (
          item.term.toLowerCase().includes(q) ||
          item.shortDesc.toLowerCase().includes(q) ||
          item.content.toLowerCase().includes(q)
        );
      }
      return true;
    }),
    [activeGroupFilter, searchQuery]
  );

  return (
    <div className="kamus-page-wrapper">
      {/* 1. Header Banner */}
      <div className="kamus-header-banner">
        <div className="kamus-header-left">
          <div className="kamus-badge-pill">
            <BookOpen size={16} />
            <span>Referensi Resmi DSS-PIK</span>
          </div>
          <h2 className="kamus-main-title">Kamus</h2>
          <p className="kamus-main-desc">
            Referensi istilah meteorologi, klimatologi, dan alur operasional DSS-PIK {INSTITUTION_SHORT_NAME}.
          </p>
        </div>
      </div>

      {/* 2. Search & Group Filter Bar */}
      <div className="kamus-search-card">
        <div className="kamus-search-box">
          <Search size={16} className="kamus-search-icon" />
          <input
            type="text"
            placeholder="Cari istilah, singkatan, ambang batas, atau alur operasional..."
            className="kamus-search-input"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
          />
          {searchQuery && (
            <button
              type="button"
              className="btn-clear-search"
              onClick={() => setSearchQuery('')}
              title="Hapus pencarian"
            >
              &times;
            </button>
          )}
        </div>

        {/* Filter Kategori: Semua, Istilah Umum, Istilah Operasional */}
        <div className="kamus-categories-row" role="tablist">
          <button
            type="button"
            className={`kamus-cat-pill ${activeGroupFilter === 'ALL' ? 'active' : ''}`}
            onClick={() => setActiveGroupFilter('ALL')}
          >
            <span>Semua Istilah</span>
          </button>
          <button
            type="button"
            className={`kamus-cat-pill ${activeGroupFilter === 'UMUM' ? 'active' : ''}`}
            onClick={() => setActiveGroupFilter('UMUM')}
          >
            <Droplets size={14} />
            <span>Istilah Umum</span>
          </button>
          <button
            type="button"
            className={`kamus-cat-pill ${activeGroupFilter === 'OPERASIONAL' ? 'active' : ''}`}
            onClick={() => setActiveGroupFilter('OPERASIONAL')}
          >
            <Activity size={14} />
            <span>Istilah Operasional</span>
          </button>
          <button
            type="button"
            className={`kamus-cat-pill ${activeGroupFilter === 'PANDUAN' ? 'active' : ''}`}
            onClick={() => setActiveGroupFilter('PANDUAN')}
          >
            <Compass size={14} />
            <span>Cara Menjalankan DSS-PIK</span>
          </button>
        </div>
      </div>

      {/* 3. Glossary Items Displayed in Sections */}
      <div className="kamus-items-container">
        <div className="kamus-results-meta">
          <span>
            Menampilkan <strong>{filteredItems.length + panduanItems.length}</strong> entri terdaftar
          </span>
          {searchQuery && (
            <span className="search-filter-tag">Pencarian: &quot;{searchQuery}&quot;</span>
          )}
        </div>

        {filteredItems.length + panduanItems.length === 0 ? (
          <div className="kamus-empty-state">
            <HelpCircle size={32} className="text-muted" />
            <p className="empty-title">Tidak ada istilah yang cocok</p>
            <p className="empty-desc">Coba gunakan kata kunci lain atau pilih &quot;Semua Istilah&quot;.</p>
          </div>
        ) : (
          <div className="kamus-two-groups-wrapper">
            {/* GROUP 0: PANDUAN CARA MENJALANKAN DSS-PIK */}
            {(activeGroupFilter === 'ALL' || activeGroupFilter === 'PANDUAN') && panduanItems.length > 0 && (
              <section className="kamus-section-group" aria-labelledby="section-panduan-dsspik">
                <div className="kamus-group-header">
                  <div className="kamus-group-header-left">
                    <Compass size={18} className="text-blue" />
                    <h3 id="section-panduan-dsspik" className="kamus-group-title">
                      Cara Menjalankan DSS-PIK (5 Halaman Utama)
                    </h3>
                  </div>
                  <span className="badge-count-pill">{panduanItems.length} Halaman</span>
                </div>

                <div className="kamus-accordion-list">
                  {panduanItems.map((item) => {
                    const isExpanded = expandedItems[item.id] !== false;
                    return (
                      <div key={item.id} className="kamus-card-item">
                        <div
                          className="kamus-card-header"
                          onClick={() => toggleExpand(item.id)}
                          role="button"
                          tabIndex={0}
                        >
                          <div className="kamus-card-title-group">
                            <span className="kamus-group-badge badge-umum">Panduan</span>
                            <h4 className="kamus-term-title">{item.term}</h4>
                          </div>

                          <div className="flex-align gap-2">
                            <span className="kamus-short-desc text-muted">{item.shortDesc}</span>
                            <button type="button" className="btn-toggle-kamus">
                              {isExpanded ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
                            </button>
                          </div>
                        </div>

                        {isExpanded && (
                          <div className="kamus-card-body">
                            <p className="kamus-full-content" style={{ whiteSpace: 'pre-line' }}>
                              {item.content}
                            </p>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              </section>
            )}
            {/* GROUP 1: ISTILAH UMUM */}
            {(activeGroupFilter === 'ALL' || activeGroupFilter === 'UMUM') && umumItems.length > 0 && (
              <section className="kamus-section-group" aria-labelledby="section-istilah-umum">
                <div className="kamus-group-header">
                  <div className="kamus-group-header-left">
                    <Droplets size={18} className="text-blue" />
                    <h3 id="section-istilah-umum" className="kamus-group-title">Istilah Umum</h3>
                  </div>
                  <span className="badge-count-pill">{umumItems.length} Istilah</span>
                </div>

                <div className="kamus-accordion-list">
                  {umumItems.map((item) => {
                    const isExpanded = expandedItems[item.id] !== false;
                    return (
                      <div key={item.id} className="kamus-card-item">
                        <div
                          className="kamus-card-header"
                          onClick={() => toggleExpand(item.id)}
                          role="button"
                          tabIndex={0}
                        >
                          <div className="kamus-card-title-group">
                            <span className="kamus-group-badge badge-umum">Umum</span>
                            <h4 className="kamus-term-title">{item.term}</h4>
                          </div>

                          <div className="flex-align gap-2">
                            <span className="kamus-short-desc text-muted">{item.shortDesc}</span>
                            <button type="button" className="btn-toggle-kamus">
                              {isExpanded ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
                            </button>
                          </div>
                        </div>

                        {isExpanded && (
                          <div className="kamus-card-body">
                            <p className="kamus-full-content" style={{ whiteSpace: 'pre-line' }}>
                              {item.content}
                            </p>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              </section>
            )}

            {/* GROUP 2: ISTILAH OPERASIONAL */}
            {(activeGroupFilter === 'ALL' || activeGroupFilter === 'OPERASIONAL') &&
              operasionalItems.length > 0 && (
                <section className="kamus-section-group" aria-labelledby="section-istilah-operasional">
                  <div className="kamus-group-header">
                    <div className="kamus-group-header-left">
                      <Activity size={18} className="text-forest" />
                      <h3 id="section-istilah-operasional" className="kamus-group-title">
                        Istilah Operasional
                      </h3>
                    </div>
                    <span className="badge-count-pill">{operasionalItems.length} Istilah</span>
                  </div>

                  <div className="kamus-accordion-list">
                    {operasionalItems.map((item) => {
                      const isExpanded = expandedItems[item.id] !== false;
                      return (
                        <div key={item.id} className="kamus-card-item">
                          <div
                            className="kamus-card-header"
                            onClick={() => toggleExpand(item.id)}
                            role="button"
                            tabIndex={0}
                          >
                            <div className="kamus-card-title-group">
                              <span className="kamus-group-badge badge-operasional">Operasional</span>
                              <h4 className="kamus-term-title">{item.term}</h4>
                            </div>

                            <div className="flex-align gap-2">
                              <span className="kamus-short-desc text-muted">{item.shortDesc}</span>
                              <button type="button" className="btn-toggle-kamus">
                                {isExpanded ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
                              </button>
                            </div>
                          </div>

                          {isExpanded && (
                            <div className="kamus-card-body">
                              <p className="kamus-full-content" style={{ whiteSpace: 'pre-line' }}>
                                {item.content}
                              </p>
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </section>
              )}
          </div>
        )}
      </div>
    </div>
  );
}
