"""
archive.py
==========
Built-in list of past regional-round (piirkonnavoor) papers for gymnasium
students, taken from the TÜ Teaduskool archive:

    https://teaduskool.ut.ee/et/olumpiaadid/eesti/bioloogiaolumpiaad/arhiiv

The app imports every exam in this list automatically the first time it runs
(see preload_archive() in app.py). Exams already present are skipped, so it
is safe to run again. To add another year, add a line here.

Only the Estonian-language versions are listed.
"""

ARCHIVE_PAGE = "https://teaduskool.ut.ee/et/olumpiaadid/eesti/bioloogiaolumpiaad/arhiiv"

ARCHIVE_EXAMS = [
    {
        "year": "2025/26",
        "questions_url": "https://teaduskool.ut.ee/sites/default/files/2026-01/TK_EBO_G%C3%9CMN_PV_k%C3%BCsimused_2025_26.pdf",
        "answers_url": "https://teaduskool.ut.ee/sites/default/files/2026-01/TK_EBO_G%C3%9CMN_PV_vastused_2025_26.pdf",
    },
    {
        "year": "2024/25",
        "questions_url": "https://teaduskool.ut.ee/sites/default/files/2025-12/TK_EBO_G%C3%9CMN_PV_k%C3%BCsimused_2024_25.pdf",
        "answers_url": "https://teaduskool.ut.ee/sites/default/files/2025-12/TK_EBO_G%C3%9CMN_PV_vastused_2024_25.pdf",
    },
    {
        "year": "2023/24",
        "questions_url": "https://teaduskool.ut.ee/sites/default/files/2024-01/tk_ebo2024_pv_ylesanded_eesti.pdf",
        "answers_url": "https://teaduskool.ut.ee/sites/default/files/2024-01/tk_ebo2024_pv_vastusteleht.pdf",
    },
    {
        "year": "2022/23",
        "questions_url": "https://teaduskool.ut.ee/sites/default/files/2023-01/EBO2023%20piirkonnavooru%20k%C3%BCsimustik%20EESTI_veebi.pdf",
        "answers_url": "https://teaduskool.ut.ee/sites/default/files/2023-01/EBO2023%20pv%20%C3%95IGED%20VASTUSED.pdf",
    },
    {
        "year": "2021/22",
        "questions_url": "https://teaduskool.ut.ee/sites/default/files/teaduskool/olympiaad/eesti/ebo_2022_pv_kusimustik.pdf",
        "answers_url": "https://teaduskool.ut.ee/sites/default/files/teaduskool/olympiaad/eesti/ebo_2022_pv_oiged_vastused.pdf",
    },
    {
        "year": "2018/19",
        "questions_url": "https://teaduskool.ut.ee/sites/default/files/teaduskool/olympiaad/eesti/ebo_2018_19_pv_gymn_kusimustik_.pdf",
        "answers_url": "https://teaduskool.ut.ee/sites/default/files/teaduskool/olympiaad/eesti/ebo_2018_19_pv_gymn_vastused.pdf",
    },
    {
        "year": "2017/18",
        "questions_url": "https://teaduskool.ut.ee/sites/default/files/teaduskool/olympiaad/eesti/ebo_2017_18_pv_gymn_kusimustik_eesti.pdf",
        "answers_url": "https://teaduskool.ut.ee/sites/default/files/teaduskool/olympiaad/eesti/ebo_2017_18_pv_gymn_oiged_vastused.pdf",
    },
]
