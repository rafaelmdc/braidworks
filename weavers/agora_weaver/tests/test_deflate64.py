"""AGORA2's archive is compressed with Deflate64, which Python's zipfile cannot read."""

from __future__ import annotations

import base64
import io
import zipfile

import pytest
from agora_weaver.deflate64 import open_member

# Model_A.xml (400 reactions), compressed by 7-Zip: 7z a -tzip -mm=Deflate64
_SEVEN_ZIP = base64.b64decode(
    "UEsDBBUAAAAJAC6sk10OyL7pyAIAAP8hAAALAAAATW9kZWxfQS54bWx12kmKVEEUQNGtiBswIl4XCeoi3IDYDQQb"
    "UPePoMM6NT2julTm/y9e5OvfH79/e/v615cPn/58/fnjxdfPb16+e79evnpiG3ZgAUtYwRo2sAt76G9myBYeYQhT"
    "WMIWjvAKVXSWkP+bIwxhCkvYwhFeoYpiCbeQH7cQprCELRzhFaool3ALj5DfoBSWsIUjvEIV1RJu4RGGkA+FErZw"
    "hFeool7CLTzCEKaQz7kWjvAKVTRLuIVHGMIUlpCP7hFeoYruEm7hEYYwhSVsId9GV6iixxJu4RGGMIUlbOEI+YL1"
    "G3ZRN/VQg5rUojZ1qJfKtmfGB7Z5gPAE4RHCM4SHCE8RHiM2286iejY61KAmtahNHeqlsi0WdVM9+AU1qUVt6lAv"
    "lW25qJt6qJ5qk1rUpg71UtlWi7qphxpUj+xFbepQL5VtvaibeqhBTarPI00d6qWybRZ1Uw81qEktqg9bQ71Utt1F"
    "3dRDDWpSi9pUnyQvlW2PRd3UQw1qUova1KH6mOxz8qJu6qEGNalFbepQL5Vt20uATT3UoCa1qE0dKtu83/CC45kN"
    "x6EGNalFbepQL5Vtsaib6vVNUJNa1KYO9VLZlou6qYfq3VRSi9rUoV4q22pRN/VQg+rFW1GbOtRLZVsv6qYealCT"
    "6q1iU4d6qWybRd3UQw1qUovqlelQL5Vtd1E39VCDmtSiNtX74Etl22NRN/VQg8q2f3PJU23qUL3s9rZ7UTf1UIOa"
    "1KI2daiXyrbtVf6mHmpQk1rUpg71Utl2FtX3FIca1KQWtalDZZtvYHwF4zuYZy5hgprUojZ1qJfKtlzUTT1U3zAl"
    "tahNHeqlsq0WdVMPNai+PitqU4d6qWzrRd3UQw1qUn032NShXirbZlE39VCDmtSi+uJzqJfKtruom3qoQU1qUZvq"
    "W91LZdtjUTf1UIOa1KI2dahs+z+XvPr3w4+/UEsBAj8DFQAAAAkALqyTXQ7IvunIAgAA/yEAAAsAJAAAAAAAAAAg"
    "gKSBAAAAAE1vZGVsX0EueG1sCgAgAAAAAAABABgAX/HKlQCQ3QEAAAAAAAAAAAAAAAAAAAAAUEsFBgAAAAABAAEA"
    "XQAAAPECAAAAAA=="
)
_EXPECTED = ("<sbml>" + "".join(f'<reaction id="R_{i}"/>' for i in range(400)) + "</sbml>").encode()


def test_a_deflate64_member_is_read_in_full():
    with zipfile.ZipFile(io.BytesIO(_SEVEN_ZIP)) as archive:
        assert archive.getinfo("Model_A.xml").compress_type == 9
        with open_member(archive, "Model_A.xml") as member:
            assert member.read() == _EXPECTED


def test_it_reads_in_pieces_as_an_xml_parser_does():
    with (
        zipfile.ZipFile(io.BytesIO(_SEVEN_ZIP)) as archive,
        open_member(archive, "Model_A.xml") as member,
    ):
        assert b"".join(iter(lambda: member.read(7), b"")) == _EXPECTED


def test_a_damaged_member_is_refused():
    damaged = bytearray(_SEVEN_ZIP)
    damaged[200] ^= 0xFF
    with (
        zipfile.ZipFile(io.BytesIO(bytes(damaged))) as archive,
        open_member(archive, "Model_A.xml") as member,
        pytest.raises(zipfile.BadZipFile),
    ):
        member.read()


def test_ordinary_members_still_go_through_zipfile():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("a.xml", "<sbml/>")
    with zipfile.ZipFile(buffer) as archive, open_member(archive, "a.xml") as member:
        assert member.read() == b"<sbml/>"
