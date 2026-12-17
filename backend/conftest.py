"""Dimuat pytest sebelum tests/conftest.py, dan sebelum aplikasi diimpor.

Hash password murah hanya untuk tes: Argon2id produksi sengaja berat dan
membuat setiap tes API (register dan login) lambat. Batas minimum untuk
produksi dijaga di app/core/config.py.
"""

import os

os.environ.setdefault("ARGON2_TIME_COST", "1")
os.environ.setdefault("ARGON2_MEMORY_COST", "8")
os.environ.setdefault("ARGON2_PARALLELISM", "1")