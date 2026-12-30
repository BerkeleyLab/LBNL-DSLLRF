"""
RF frequency <-> RFDC fine-mixer settings (NCO frequency and Nyquist zone), so that operators set the RF frequency
(e.g. 3000 MHz) and never the signed NCO frequency or the zone.

The RFDC Nyquist zone setting is odd/even (zones 1 and 2), so an RF frequency f must satisfy 0 <= f < Fs:
    zone = floor(f / (Fs/2)) + 1
In an even zone the spectrum is inverted, and the NCO sign flips accordingly. The DAC NCO moves baseband up to f, the
ADC NCO moves f down to baseband, so their signs are opposite:
    DAC: nco = +f (odd zone), -f (even zone)
    ADC: nco = -f (odd zone), +f (even zone)
These reproduce the settings used on hardware: the ALS carrier 3 GHz at Fs = 4 GSPS is DAC -3000 MHz, ADC +3000 MHz,
zone 2 (mimo_mts/config.py); a 125 MHz loopback at 4 GSPS is DAC +125 MHz, ADC -125 MHz, zone 1.
"""


def nyquist_zone(rf_mhz: float, fs_mhz: float) -> int:
    """Nyquist zone (1 or 2) of rf_mhz at the sampling rate fs_mhz; raises ValueError outside [0, fs_mhz)."""
    if not 0 <= rf_mhz < fs_mhz:
        raise ValueError(f"RF frequency {rf_mhz} MHz outside [0, {fs_mhz}) MHz (Nyquist zones 1 and 2)")
    return int(rf_mhz // (fs_mhz / 2)) + 1


def _sign(zone: int) -> int:
    return 1 if zone % 2 else -1


def rf_to_nco(rf_mhz: float, fs_mhz: float, converter: str) -> tuple[float, int]:
    """(NCO frequency in MHz, Nyquist zone) for an RF frequency; converter is "adc" or "dac"."""
    zone = nyquist_zone(rf_mhz, fs_mhz)
    sign = _sign(zone) if converter == "dac" else -_sign(zone)
    return sign * rf_mhz, zone


def nco_to_rf(nco_mhz: float, zone: int, converter: str) -> float:
    """RF frequency in MHz for an NCO setting (inverse of rf_to_nco; negative for a non-standard sign)."""
    sign = _sign(int(zone)) if converter == "dac" else -_sign(int(zone))
    return sign * nco_mhz


def nco_register(nco_mhz: float, zone: int, fs_mhz: float) -> float:
    """
    Frequency in the NCO registers, -Fs/2 to Fs/2, for a mixer setting. As in the RFdc driver (XRFdc_SetMixerSettings),
    a frequency beyond +-Fs/2 is folded, and its sign flips in an even zone.
    """
    if abs(nco_mhz) <= fs_mhz / 2:
        return nco_mhz
    folded = (nco_mhz + fs_mhz / 2) % fs_mhz - fs_mhz / 2
    return _sign(int(zone)) * folded


def nco_readback(read_mhz: float, zone: int, fs_mhz: float, set_mhz: float) -> float:
    """
    NCO frequency the hardware has, from the driver's readback (MixerSettings["Freq"]) and the zone read with it.

    The driver reads the registers, then unfolds the value with the frequency this process set last, so after a lost
    setting it can return a frequency that nobody set (-5000 MHz for registers at 0). So compare the registers:
    if they hold set_mhz, return set_mhz; otherwise return the frequency they stand for in this zone (0 to Fs/2 in
    zone 1, Fs/2 to Fs in zone 2, either sign).
    """
    reg = nco_register(read_mhz, zone, fs_mhz)
    diff = (reg - nco_register(set_mhz, zone, fs_mhz)) % fs_mhz
    if min(diff, fs_mhz - diff) < 1e-6:  # 1 Hz; the registers resolve Fs / 2**48
        return set_mhz
    if zone % 2 == 0:
        reg = -(reg + fs_mhz if reg <= 0 else reg - fs_mhz)
    return round(reg, 6)


if __name__ == "__main__":
    # Self-check against the settings used on hardware
    assert rf_to_nco(3000, 4000, "dac") == (-3000, 2)
    assert rf_to_nco(3000, 4000, "adc") == (3000, 2)
    assert rf_to_nco(125, 4000, "dac") == (125, 1)
    assert rf_to_nco(125, 4000, "adc") == (-125, 1)
    assert rf_to_nco(0, 5000, "dac") == (0, 1)
    assert rf_to_nco(3000, 5000, "adc") == (3000, 2)
    for conv in ("adc", "dac"):
        for f in (0, 125, 2499.9, 2500, 2997.84, 4999):
            assert nco_to_rf(*rf_to_nco(f, 5000, conv), conv) == f
    # Readbacks seen on the ZCU208 at 5 GSPS: the setting comes back exactly
    assert nco_readback(-3000.0000000000073, 2, 5000, -3000) == -3000
    assert nco_readback(3000.0000000000073, 1, 5000, 3000) == 3000
    assert nco_readback(-499.9999999999893, 1, 5000, -500) == -500
    # Setting lost while the driver still remembers -3000 MHz: registers at 0 in zone 1, then only the zone changed
    assert nco_readback(-5000, 1, 5000, -3000) == 0
    assert nco_readback(-7000, 1, 5000, -3000) == -2000
    # Another setting in the hardware (3.1 GHz)
    assert nco_readback(-3100, 2, 5000, -3000) == -3100
    print("rfdc_freq self-check passed")
