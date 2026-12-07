"""
DSS-PIK Institutional & System Identity Configuration (Single Source of Truth).

Seluruh modul backend (JSON publication generator, JSON map export generator,
validator, API metadata, launcher, dan eksportir data) wajib merujuk ke
konstanta pada modul ini agar identitas institusi selalu konsisten.
"""

SYSTEM_NAME = "DSS-PIK"
INSTITUTION_NAME = "BMKG Stasiun Meteorologi Kelas II Raja Haji Fisabilillah Tanjungpinang"
INSTITUTION_SHORT_NAME = "Stasiun Meteorologi Kelas II Raja Haji Fisabilillah Tanjungpinang"
PROVINCE_CODE = "21"
PROVINCE_NAME = "Kepulauan Riau"

# Canonical 5 Automatic Rain Gauge (ARG) stations in Kepulauan Riau (confirmed via stations table & ARG_2026.xlsx)
ARG_STATION_IDS = frozenset({
    "21010603B",  # ARG Bintan Timur
    "21010802B",  # ARG Tembeling
    "21020402B",  # ARG Tanjung Balai Karimun
    "21040101B",  # ARG Singkep
    "21710501B",  # ARG Pulau Setokok
})

