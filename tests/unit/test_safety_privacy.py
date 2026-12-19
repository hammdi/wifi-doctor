import logging

import pytest

from wifi_doctor.core.privacy import (RedactingFilter, hash_identifier, is_locally_administered, load_or_create_salt,
                                      redact, register_secret)
from wifi_doctor.core.runner import ReadOnlyViolation, Runner, check_allowed


@pytest.mark.parametrize("args", [
    ["networksetup", "-setdnsservers", "Wi-Fi", "1.1.1.1"],
    ["route", "add", "default", "10.0.0.1"],
    ["route", "-n", "delete", "default"],
    ["arp", "-d", "192.168.100.1"],
    ["scutil", "--set", "HostName", "x"],
    ["ipconfig", "set", "en0", "DHCP"],
    ["dns-sd", "-R", "x", "_http._tcp", "local", "80"],
    ["curl", "-X", "POST", "https://speed.cloudflare.com/__down?bytes=1"],
    ["curl", "-s", "https://example.com/"],
    ["curl", "-o", "/tmp/x", "https://speed.cloudflare.com/__down?bytes=1"],
    ["networkQuality", "-S", "8080"],
    ["ping", "-f", "1.1.1.1"],
    ["sudo", "wdutil", "info"],
    ["ifconfig", "en0", "down"],
    ["pfctl", "-d"],
    ["sh", "-c", "echo hi"],
    [],
])
def test_forbidden_commands_are_rejected(args):
    with pytest.raises(ReadOnlyViolation):
        check_allowed(args)


@pytest.mark.parametrize("args", [
    ["route", "-n", "get", "default"], ["scutil", "--dns"], ["ipconfig", "getifaddr", "en0"],
    ["arp", "-an"], ["dns-sd", "-B", "_services._dns-sd._udp", "local."],
    ["curl", "-s", "-o", "/dev/null", "https://speed.cloudflare.com/__down?bytes=100"],
    ["system_profiler", "SPAirPortDataType", "-json"], ["networkQuality", "-c", "-u"],
])
def test_read_only_commands_allowed(args):
    assert check_allowed(args)[0].startswith("/")


def test_runner_reports_forbidden_without_executing():
    r = Runner().run(["route", "delete", "default"])
    assert r.error == "forbidden" and not r.ok


def test_redaction_of_macs_and_secrets():
    register_secret("MyHomeNet")
    s = redact("joined MyHomeNet via 3c:00:00:aa:bb:03 and 1:0:5e:0:0:fb at 13:37:37.141 fe80::123:5678:9abc:def0")
    assert "MyHomeNet" not in s and "3c:ff" not in s and "1:0:5e" not in s
    assert "13:37:37.141" in s and "fe80::123:5678:9abc:def0" in s


def test_logging_filter_redacts(caplog):
    logger = logging.getLogger("wifi_doctor.test")
    logger.addFilter(RedactingFilter())
    with caplog.at_level(logging.INFO):
        logger.info("device %s", "aa:bb:cc:dd:ee:ff")
    assert "aa:bb:cc" not in caplog.text and "<mac>" in caplog.text


def test_mac_hash_is_salted_stable_and_normalized(tmp_path):
    salt = load_or_create_salt(tmp_path / ".salt")
    assert load_or_create_salt(tmp_path / ".salt") == salt
    assert (tmp_path / ".salt").stat().st_mode & 0o777 == 0o600
    assert hash_identifier("b0:00:00:aa:6:1", salt) == hash_identifier("B0:00:00:AA:06:01", salt)
    assert hash_identifier("b0:00:00:aa:6:1", salt) != hash_identifier("b0:00:00:aa:6:1", b"other")


def test_locally_administered_bit():
    assert is_locally_administered("1e:00:00:aa:bb:99")
    assert not is_locally_administered("b0:00:00:aa:06:01")


@pytest.mark.parametrize("args", [
    ["fping", "-a", "-q", "-r", "1", "-t", "300", "-i", "5", "-g", "192.168.100.0/24"],
    ["fping", "-a", "10.0.0.7", "10.0.0.8"],
    ["fping", "-g", "169.254.1.0/24"],
])
def test_fping_allows_only_local_private_ranges(args):
    assert check_allowed(args)[0] == "/usr/bin/fping"


@pytest.mark.parametrize("args", [
    ["fping", "-a", "-g", "8.8.8.0/24"],          # public network: would scan someone else's hosts
    ["fping", "1.1.1.1"],
    ["fping", "-g", "10.0.0.0/8"],                # private but far too large
    ["fping", "-g", "192.168.0.0/16"],
    ["fping", "-f", "/tmp/targets"],              # targets from a file bypass the check
    ["fping", "-a", "-q"],                        # no target
    ["fping", "-g"],
    ["fping", "-g", "example.com"],
])
def test_fping_rejects_external_or_large_targets(args):
    with pytest.raises(ReadOnlyViolation):
        check_allowed(args)
