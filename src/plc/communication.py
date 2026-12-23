# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Offline communication configuration and source-aware conflict detection."""
from dataclasses import dataclass
from ipaddress import IPv4Address
from .validation import DEVICE_ADDRESS_RE

from .device_profiles import device_address_rules


@dataclass(frozen=True)
class Location:
    member: str
    offset: int | None = None
    field: str | None = None
    stream: str | None = None


@dataclass(frozen=True)
class Ethernet:
    ip: str | None
    locations: tuple[Location, ...]
    state: str = "configured"


@dataclass(frozen=True)
class Listener:
    protocol: str
    port: int
    slot: int
    location: Location
    transport: str = "TCP"


@dataclass(frozen=True)
class Station:
    network: str
    number: int
    role: str
    location: Location
    occupied: int = 1


@dataclass(frozen=True)
class Refresh:
    network: str
    channel: str
    device: str
    start: int
    count: int
    direction: str
    location: Location

    @property
    def last(self):
        return self.start + self.count - 1


@dataclass(frozen=True)
class Serial:
    channel: int
    enabled: bool
    protocol: str | None
    baud: int | None
    data_bits: int | None
    parity: str | None
    stop_bits: int | None
    interface: str | None
    location: Location


@dataclass(frozen=True)
class Allocation:
    device: str
    points: int
    location: Location


@dataclass(frozen=True)
class Communication:
    cpu: str
    ethernet: Ethernet | None = None
    listeners: tuple[Listener, ...] = ()
    stations: tuple[Station, ...] = ()
    refresh: tuple[Refresh, ...] = ()
    serial: tuple[Serial, ...] = ()
    coverage: tuple[str, ...] = ()
    allocations: tuple[Allocation, ...] = ()


@dataclass(frozen=True)
class Reference:
    address: str
    access: str
    location: Location
    language: str
    count: int = 1


@dataclass(frozen=True)
class Finding:
    code: str
    address: str
    locations: tuple[Location, ...]
    projects: tuple[str, ...] = ()


def explicit_ipv4(value):
    if not isinstance(value, str):
        raise ValueError("Expected a dotted IPv4 address")
    ip = IPv4Address(value)
    if ip.is_unspecified or ip.is_multicast or ip.is_loopback or int(ip) == 0xffffffff:
        raise ValueError("Expected a unicast IPv4 address for a PLC interface")
    return ip


def _region(rules, prefix, first, last):
    radix = rules.get(prefix, {}).get("radix", 10)
    fmt = {8: "o", 10: "d", 16: "X"}[radix]
    head, tail = f"{prefix}{first:{fmt}}", f"{prefix}{last:{fmt}}"
    return head if first == last else f"{head}–{tail}"


def _gaps(start, last, segments):
    cursor = start
    for first, end in sorted(segments):
        if end < cursor or first > last:
            continue
        if first > cursor:
            yield cursor, first - 1
        cursor = max(cursor, end + 1)
    if cursor <= last:
        yield cursor, last


def audit_project(config, references=(), *, bus_windows=()):
    """Check CPU numbering and explicit bus-owned areas.

    Ordinary M/D addresses outside known refresh maps may be general-purpose.
    bus_windows declares reserved local ranges where every referenced point is
    expected to belong to a refresh map on the named network/channel.
    """
    findings = []
    rules = device_address_rules(config.cpu)["families"]
    maps = config.refresh
    allocations = {item.device: item for item in config.allocations}
    for i, item in enumerate(maps):
        scope = rules.get(item.device)
        segments = scope["regions"] if scope is not None else ()
        allocation = allocations.get(item.device)
        locations = (item.location,)
        if allocation is not None:
            locations += (allocation.location,)
            segments = [(lo, min(hi, allocation.points - 1)) for lo, hi in segments if lo < allocation.points]
        if scope is None:
            findings.append(Finding("refresh_device_unverified", item.device, (item.location,)))
        elif item.count <= 0 or item.start < 0:
            findings.append(Finding("refresh_out_of_range", f"{item.device}{item.start}", (item.location,)))
        else:
            for first, end in _gaps(item.start, item.last, segments):
                findings.append(Finding("refresh_out_of_range", _region(rules, item.device, first, end),
                                        locations))
        for other in maps[:i]:
            first, end = max(item.start, other.start), min(item.last, other.last)
            if item.device == other.device and first <= end:
                findings.append(Finding("refresh_overlap", _region(rules, item.device, first, end),
                                        (other.location, item.location)))
    for ref in references:
        match = DEVICE_ADDRESS_RE.fullmatch(ref.address.upper())
        if not match or ref.count < 1:
            continue
        prefix, number = match.group(1, 2)
        if prefix not in rules:
            continue
        try:
            start = int(number, rules[prefix]["radix"])
        except ValueError:
            continue
        end = start + ref.count - 1
        if ref.access in {"write", "read_write"}:
            for item in maps:
                first, last = max(item.start, start), min(item.last, end)
                if prefix == item.device and item.direction == "bus_to_plc" and first <= last:
                    address = ref.address if ref.count == 1 else _region(rules, prefix, first, last)
                    findings.append(Finding("write_to_refresh_input", address, (ref.location, item.location)))
        for window in bus_windows:
            first, last = max(window.start, start), min(window.last, end)
            if window.device != prefix or first > last:
                continue
            segments = [(item.start, item.last) for item in maps
                        if (item.device, item.network, item.channel) == (prefix, window.network, window.channel)]
            for missing, tail in _gaps(first, last, segments):
                findings.append(Finding("unmapped_bus_address", _region(rules, prefix, missing, tail),
                                        (ref.location, window.location)))
    return tuple(dict.fromkeys(findings))


def audit_network(projects, *, ethernet_domains=None, station_domains=None):
    """Compare a caller-selected fleet. Domain labels describe separate physical networks."""
    ethernet_domains = ethernet_domains or {}
    station_domains = station_domains or {}
    groups = {}
    findings = []

    def claim(code, key, address, project, location):
        entries = groups.setdefault((code, key), [])
        for other, origin in entries:
            if other != project or code != "duplicate_ip":
                findings.append(Finding(code, address, (origin, location), (other, project)))
        entries.append((project, location))

    for project, config in sorted(projects.items()):
        eth = config.ethernet
        if eth and eth.ip and eth.state == "configured":
            domain = ethernet_domains.get(project, "")
            claim("duplicate_ip", (domain, eth.ip), eth.ip, project, eth.locations[0])
            for row in config.listeners:
                claim("duplicate_port", (domain, eth.ip, row.transport, row.port),
                      f"{eth.ip}:{row.port}/{row.transport}", project, row.location)
        for row in config.stations:
            domain = station_domains.get((project, row.network))
            if domain is None:
                continue
            for number in range(row.number, row.number + row.occupied):
                claim("duplicate_station", (domain, number), f"{domain}/{number}", project, row.location)
    return tuple(findings)
