"""Cloud adapters — OneDrive / Google Drive / Yandex.Disk (API plane).

Local sync folders are CLOUD_SYNCED zones: never mutated locally.
All cloud mutations go through ASK plans with the 'approve cloud' word.
"""
