"""Both PE modes must agree with the ABI tag before accepting a native context."""
from pathlib import Path
import subprocess
import unittest


class ProviderVersion(unittest.TestCase):
    def test_identity(self):
        include=Path(__file__).resolve().parents[2]/'src/runtime'
        for lite in (False,True):
            with self.subTest(lite=lite):
                subprocess.run(['clang++','-std=c++17','-Wall','-Wextra','-Werror',
                                '-fsyntax-only','-I',include,
                                '-DWF_FSR412_LITE=1' if lite else '-UWF_FSR412_LITE',
                                '-x','c++','-'],check=True,text=True,input=r"""
                #include "fsr4_ffx_status.hpp"
                #include "fsr4_full_metal_abi.h"
                #include <string_view>
                #ifdef WF_FSR412_LITE
                static_assert(wfFsr4VersionId==0x5746465352340102ull);
                static_assert(std::string_view(wfFsr4VersionName)=="4.1.2 Lite WineForge experimental");
                static_assert(!wfFsr4MatchesModel(0) && !wfFsr4MatchesModel(0x040002) && wfFsr4MatchesModel(0x040102));
                #else
                static_assert(wfFsr4VersionId==0x5746465352340002ull);
                static_assert(std::string_view(wfFsr4VersionName)=="4.0.2 WineForge experimental");
                static_assert(wfFsr4MatchesModel(0) && wfFsr4MatchesModel(0x040002) && !wfFsr4MatchesModel(0x040102));
                #endif
                """)
