# Verified retail disc revisions, as reported by PARAM.SFO and SHA-256.
TITLES = {
    "prostreet": ("ProStreet", "BLES00175",
                 "07c98e0b0ebe6f0e28786f94804816a3687aab6afc86ef6f02c9e3632af477f8",
                 "43a4c91b8fd00c27062446553cd121478aebfc76d571ca3d60f8a1298fbb4575"),
    "carbon": ("Carbon", "BLUS30016",
               "8b945a9a1786b46a444a954cf35b4ae3fe33289c7961996679e2e0ffeaa2c49b",
               "2823ce209e727ccbcb7011a68c9ae9e34b1b58b47767461bad07be3930a26675"),
    "undercover": ("Undercover", "BLES00449",
                   "678c5a8502d0ee7e452830488cfbbb1862169c63d37a2a4abc4228dabeb4b3af",
                   "e8b358992639813ed0e1ab8698f3228fe866409aafaf29d44c7107fc852c817f"),
    "hotpursuit": ("Hot Pursuit", "BLES00950",
                   "95809f1bd453a20cd6f0f3241c0f6878139d8d0619489c69df9a315e7ba1a73d",
                   "ae0a8cc25b0b2fe116520d2df661ae7a45dbe7e4b86ddb79acdc5b12c03df457"),
    "mostwanted": ("Most Wanted", "BLES01660",
                   "528408b3bd1e7c887b0d7aba075e0b1add050001f6cd30229d178d74cd501f6e",
                   "a6b706a3c025cc1c2c084f66b31d17d607199d8230248ebafa99b14167d67a6d"),
    "shift": ("Shift", "BLES00682",
              "210cee81703d939daac7c4c81f16bbb9fdf3ba08498be8d0096f71dd3967f8a3",
              "846afa44bda202443c1ee4c9bda0b9dddd5dfe1cccbc99dbd049905e3e28b877"),
    "rivals": ("Rivals", "BLES01894",
               "35deddac010c5c3cec6ea2007f7f6fe54621bee8f9658fb0be0abae6c196a3cc",
               "2bfab4e81374c387c30ad6eb143aa16c44c0d789280943a840da4e1891eda188"),
    "therun": ("The Run", "BLES01298",
               "20d30bcb8f6c999131af723d640884d9a8cf79285f64254999e385e9fe3b3bd2",
               "0bd8cd1f24f576f9e13bd29c02c8caaffdf6f8ac313c181d783e85dcd4de7220"),
}

# PARAM.SFO VERSION of each verified disc, where it is not 01.00.
DISC_VERSIONS = {"rivals": "01.01", "therun": "01.01"}

# Other PARAM.SFO title IDs that the same verified disc can carry. Most Wanted's BLES01659
# release (En,Fr,De,Es,It,Nl,Pl,Ru,Ar) has the BLES01660 EBOOT.BIN byte for byte (SHA-256
# checked 22 Dec 2026). Hot Pursuit's BLES00949 release (En,Fr,De,Es,It,Nl) has the BLES00950
# EBOOT.BIN byte for byte (SHA-256 checked 22 Dec 2026). The import still checks the EBOOT.BIN
# hash and installs under the main ID.
TITLE_ALIASES = {"mostwanted": "BLES01659", "hotpursuit": "BLES00949"}
