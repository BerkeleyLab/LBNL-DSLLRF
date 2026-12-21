from importlib.resources import files

import xrfdc  # pyright: ignore[reportMissingModuleSource]  # board-only; stub in typings/

import mimo_mts.overlays as overlays
import mimo_mts.utils.clk104 as clk104
from mimo_mts.utils.boards import lbl208, zcu208, zcu216

#   * MIMO_ : direct sampling without decimation
#   * LLRF_ : decimate by 8 at RFDC, LLRF loop control DSP included
# Optional keys: "front_panel_gui" (default False): run the chassis front-panel GUI (LBL208 only; needs the
# ui_board_hard_axi core in the overlay and the py_ui_board package, which is installed by hand for now)


ol_configs = {
    "MIMO_ZCU208": {
        "bitfile_name": files(overlays).joinpath("zcu208/mimo_mts.bit"),
        "board": zcu208,
        "clk104_tcs": {
            "lmk_tcs": files(clk104).joinpath("LMK04828_500M_CLKin0.tcs"),
            "lmxadc_tcs": files(clk104).joinpath("LMX2594_4G.tcs"),
            "lmxdac_tcs": files(clk104).joinpath("LMX2594_4G.tcs"),
            "verify": True,
        },
        "sampling_rate_hz": {
            "adc": 4.0e9,
            "dac": 4.0e9,
        },
        "rfdc": {
            "adc_decimation_factor": 1,
            "dac_interpolation_factor": 2,
            "mixer": {
                "adc_mixer_nco_freq_mhz": 0,
                "adc_mixer_nco_nyquist": 1,
                "adc_mixer_nco_phase": 0,
                "adc_mixer_mode": xrfdc.MIXER_MODE_R2C,
                "dac_mixer_nco_freq_mhz": 0,
                "dac_mixer_nco_nyquist": 1,
                "dac_mixer_nco_phase": 0,
                "dac_mixer_mode": xrfdc.MIXER_MODE_C2R,
            },
            "mts": {
                "mts_adc_target_latency": 96,
                "mts_dac_target_latency": 128,
            },
        },
        "ioc": {"decimation": 16},
    },
    "MIMO_IQ_ZCU208": {
        "bitfile_name": files(overlays).joinpath("zcu208/mimo_mts_iq.bit"),
        "board": zcu208,
        "clk104_tcs": {
            "lmk_tcs": files(clk104).joinpath("LMK04828_500M_CLKin0.tcs"),
            "lmxadc_tcs": files(clk104).joinpath("LMX2594_4G.tcs"),
            "lmxdac_tcs": files(clk104).joinpath("LMX2594_4G.tcs"),
            "verify": True,
        },
        "sampling_rate_hz": {
            "adc": 4.0e9,
            "dac": 4.0e9,
        },
        "rfdc": {
            "adc_decimation_factor": 1,
            "dac_interpolation_factor": 2,
            "mixer": {
                "adc_mixer_nco_freq_mhz": 0,
                "adc_mixer_nco_nyquist": 1,
                "adc_mixer_nco_phase": 0,
                "adc_mixer_mode": xrfdc.MIXER_MODE_C2C,
                "dac_mixer_nco_freq_mhz": 0,
                "dac_mixer_nco_nyquist": 1,
                "dac_mixer_nco_phase": 0,
                "dac_mixer_mode": xrfdc.MIXER_MODE_C2C,
            },
            "mts": {
                "mts_adc_target_latency": 96,
                "mts_dac_target_latency": 240,
            },
        },
        "ioc": {"decimation": 16},
    },
    "MIMO_5G_ZCU208": {
        "bitfile_name": files(overlays).joinpath("zcu208/mimo_mts_5g.bit"),
        "board": zcu208,
        "sampling_rate_hz": {
            "adc": 5.0e9,
            "dac": 5.0e9,
        },
        "clk104_tcs": {
            "lmk_tcs": files(clk104).joinpath("LMK04828_500M_CLKin0.tcs"),
            "lmxadc_tcs": files(clk104).joinpath("LMX2594_5G.tcs"),
            "lmxdac_tcs": files(clk104).joinpath("LMX2594_5G.tcs"),
            "verify": True,
        },
        "rfdc": {
            "adc_decimation_factor": 1,
            "dac_interpolation_factor": 2,
            "mixer": {
                "adc_mixer_nco_freq_mhz": 0,
                "adc_mixer_nco_nyquist": 1,
                "adc_mixer_nco_phase": 0,
                "adc_mixer_mode": xrfdc.MIXER_MODE_R2C,
                "dac_mixer_nco_freq_mhz": 0,
                "dac_mixer_nco_nyquist": 1,
                "dac_mixer_nco_phase": 0,
                "dac_mixer_mode": xrfdc.MIXER_MODE_C2R,
            },
            "mts": {
                "mts_adc_target_latency": 106,
                "mts_dac_target_latency": 320,
            },
        },
        "ioc": {"decimation": 20},
    },
    "MIMO_5G_LBL208": {
        "bitfile_name": files(overlays).joinpath("lbl208/mimo_mts_5g.bit"),
        "board": lbl208,
        "sampling_rate_hz": {
            "adc": 5.0e9,
            "dac": 5.0e9,
        },
        "clk104_tcs": {
            "lmk_tcs": files(clk104).joinpath("LMK04828_500M_CLKin0_DIST.tcs"),  # CLK104A
            "lmxadc_tcs": files(clk104).joinpath("LMX2594_5G.tcs"),
            "lmxdac_tcs": files(clk104).joinpath("LMX2594_5G.tcs"),
            "verify": True,
        },
        "rfdc": {
            "adc_decimation_factor": 1,
            "dac_interpolation_factor": 2,
            "mixer": {
                "adc_mixer_nco_freq_mhz": 0,
                "adc_mixer_nco_nyquist": 1,
                "adc_mixer_nco_phase": 0,
                "adc_mixer_mode": xrfdc.MIXER_MODE_R2C,
                "dac_mixer_nco_freq_mhz": 0,
                "dac_mixer_nco_nyquist": 1,
                "dac_mixer_nco_phase": 0,
                "dac_mixer_mode": xrfdc.MIXER_MODE_C2R,
            },
            "mts": {
                "mts_adc_target_latency": 108,
                "mts_dac_target_latency": 320,
            },
        },
        "ioc": {"decimation": 20},
    },
    "MIMO_MAX_ZCU208": {
        "bitfile_name": files(overlays).joinpath("zcu208/mimo_mts_max.bit"),
        "board": zcu208,
        "sampling_rate_hz": {
            "adc": 5.0e9,
            "dac": 7.0e9,
        },
        "clk104_tcs": {
            "lmk_tcs": files(clk104).joinpath("LMK04828_500M_CLKin0.tcs"),
            "lmxadc_tcs": files(clk104).joinpath("LMX2594_5G.tcs"),
            "lmxdac_tcs": files(clk104).joinpath("LMX2594_7G.tcs"),
        },
        "rfdc": {
            "adc_decimation_factor": 1,
            "dac_interpolation_factor": 2,
            "mixer": {
                "adc_mixer_nco_freq_mhz": 0,
                "adc_mixer_nco_nyquist": 1,
                "adc_mixer_nco_phase": 0,
                "adc_mixer_mode": xrfdc.MIXER_MODE_R2C,
                "dac_mixer_nco_freq_mhz": 0,
                "dac_mixer_nco_nyquist": 1,
                "dac_mixer_nco_phase": 0,
                "dac_mixer_mode": xrfdc.MIXER_MODE_C2R,
            },
            "mts": {
                "mts_adc_target_latency": 106,
                "mts_dac_target_latency": 476,
            },
        },
        "ioc": {"decimation": 20},
    },
    "MIMO_LBL208": {
        "bitfile_name": files(overlays).joinpath("lbl208/mimo_mts.bit"),
        "board": lbl208,
        "sampling_rate_hz": {
            "adc": 4.0e9,
            "dac": 4.0e9,
        },
        "clk104_tcs": {
            "lmk_tcs": files(clk104).joinpath("LMK04828_500M_CLKin0_DIST.tcs"),
            "lmxadc_tcs": files(clk104).joinpath("LMX2594_4G.tcs"),
            "lmxdac_tcs": files(clk104).joinpath("LMX2594_4G.tcs"),
            "verify": True,
        },
        "rfdc": {
            "adc_decimation_factor": 1,
            "dac_interpolation_factor": 2,
            "mixer": {
                "adc_mixer_nco_freq_mhz": 0,
                "adc_mixer_nco_nyquist": 1,
                "adc_mixer_nco_phase": 0,
                "adc_mixer_mode": xrfdc.MIXER_MODE_R2C,
                "dac_mixer_nco_freq_mhz": 0,
                "dac_mixer_nco_nyquist": 1,
                "dac_mixer_nco_phase": 0,
                "dac_mixer_mode": xrfdc.MIXER_MODE_C2R,
            },
            "mts": {
                "mts_adc_target_latency": 96,
                "mts_dac_target_latency": 128,
            },
        },
        "ioc": {"decimation": 16},
    },
    "MIMO_ZCU216": {
        "bitfile_name": files(overlays).joinpath("zcu216/mimo_mts.bit"),
        "board": zcu216,
        "sampling_rate_hz": {
            "adc": 2.0e9,
            "dac": 4.0e9,
        },
        "clk104_tcs": {
            "lmk_tcs": files(clk104).joinpath("LMK04828_500M_CLKin0.tcs"),
            "lmxadc_tcs": files(clk104).joinpath("LMX2594_2G.tcs"),
            "lmxdac_tcs": files(clk104).joinpath("LMX2594_4G.tcs"),
        },
        "rfdc": {
            "adc_decimation_factor": 1,
            "dac_interpolation_factor": 2,
            "mixer": {
                "adc_mixer_nco_freq_mhz": 0,
                "adc_mixer_nco_nyquist": 1,
                "adc_mixer_nco_phase": 0,
                "adc_mixer_mode": xrfdc.MIXER_MODE_R2C,
                "dac_mixer_nco_freq_mhz": 0,
                "dac_mixer_nco_nyquist": 1,
                "dac_mixer_nco_phase": 0,
                "dac_mixer_mode": xrfdc.MIXER_MODE_C2R,
            },
            "mts": {
                "mts_adc_target_latency": 104,
                "mts_dac_target_latency": 136,
            },
        },
        "ioc": {"decimation": 16},
    },
    "ALS_LLRF_LBL208": {
        "bitfile_name": files(overlays).joinpath("lbl208/als_llrf_mts.bit"),
        "board": lbl208,
        "sampling_rate_hz": {
            "adc": 4.0e9,
            "dac": 4.0e9,
        },
        "clk104_tcs": {
            "lmk_tcs": files(clk104).joinpath("LMK04828_500M_CLKin0_DIST.tcs"),
            "lmxadc_tcs": files(clk104).joinpath("LMX2594_4G.tcs"),
            "lmxdac_tcs": files(clk104).joinpath("LMX2594_4G.tcs"),
            "verify": True,
        },
        "device_tree_segments": ["/boot/lmxadc.dtbo"],
        "si570_freq_mhz": 156.1375,
        "front_panel_gui": True,  # chassis front panel (ui_board_hard_axi, py_ui_board); off when absent
        "rfdc": {
            "adc_decimation_factor": 8,
            "dac_interpolation_factor": 8,
            "mixer": {
                "adc_mixer_nco_freq_mhz": 3000,
                "adc_mixer_nco_nyquist": 2,
                "adc_mixer_nco_phase": 0,
                "adc_mixer_mode": xrfdc.MIXER_MODE_R2C,
                "dac_mixer_nco_freq_mhz": -3000,
                "dac_mixer_nco_nyquist": 2,
                "dac_mixer_nco_phase": 0,
                "dac_mixer_mode": xrfdc.MIXER_MODE_C2R,
            },
            "mts": {
                "mts_adc_target_latency": 96,
                "mts_dac_target_latency": 256,
            },
        },
        "ioc": {"decimation": 2},
    },
    "ALS_LLRF_ZCU208": {
        "bitfile_name": files(overlays).joinpath("zcu208/als_llrf_mts.bit"),
        "board": zcu208,
        "sampling_rate_hz": {
            "adc": 4.0e9,
            "dac": 4.0e9,
        },
        "clk104_tcs": {
            "lmk_tcs": files(clk104).joinpath("LMK04828_500M_CLKin0.tcs"),
            "lmxadc_tcs": files(clk104).joinpath("LMX2594_4G.tcs"),
            "lmxdac_tcs": files(clk104).joinpath("LMX2594_4G.tcs"),
            "verify": True,
        },
        # "device_tree_segments": ["/boot/lmxadc.dtbo"],
        "si570_freq_mhz": 156.1375,
        "rfdc": {
            "adc_decimation_factor": 8,
            "dac_interpolation_factor": 8,
            "mixer": {
                "adc_mixer_nco_freq_mhz": 3000,
                "adc_mixer_nco_phase": 0,
                "adc_mixer_nco_nyquist": 2,
                "adc_mixer_mode": xrfdc.MIXER_MODE_R2C,
                "dac_mixer_nco_freq_mhz": -3000,
                "dac_mixer_nco_nyquist": 2,
                "dac_mixer_nco_phase": 0,
                "dac_mixer_mode": xrfdc.MIXER_MODE_C2R,
            },
            "mts": {
                "mts_adc_target_latency": 96,
                "mts_dac_target_latency": 256,
            },
        },
        "ioc": {"decimation": 2},
    },
    "CONFIG_EVR_LBL208": {
        "bitfile_name": files(overlays).joinpath("lbl208/config_evr.bit"),
        "board": lbl208,
        "clk104_tcs": {
            "lmk_tcs": files(clk104).joinpath("LMK04828_500M_CLKin0_DIST.tcs"),
            "lmxadc_tcs": files(clk104).joinpath("LMX2594_4G.tcs"),
            "lmxdac_tcs": files(clk104).joinpath("LMX2594_4G.tcs"),
        },
        "si570_freq_mhz": 156.1375,
    },
    "CONFIG_EVR_ZCU208": {
        "bitfile_name": files(overlays).joinpath("zcu208/config_evr.bit"),
        "board": zcu208,
        "clk104_tcs": {
            "lmk_tcs": files(clk104).joinpath("LMK04828_500M_CLKin0.tcs"),
            "lmxadc_tcs": files(clk104).joinpath("LMX2594_4G.tcs"),
            "lmxdac_tcs": files(clk104).joinpath("LMX2594_4G.tcs"),
        },
        "si570_freq_mhz": 156.25,
    },
    "BASE_ZCU208": {
        "bitfile_name": files(overlays).joinpath("zcu208/base.bit"),
        "board": zcu208,
    },
    "BASE_LBL208": {
        "bitfile_name": files(overlays).joinpath("lbl208/base.bit"),
        "board": lbl208,
    },
}

# als_llrf_core_mts (uspas_llrf plan step 19e, pilot): als_llrf_mts with its LLRF block built on llrf_core_ip from
# uspas_llrf (designs/<BOARD>/als_llrf_core_mts); IOCs in mimo_mts/ioc/core_iocs.py. Its converters run at 5 GS/s
# with 10x decimation and interpolation, so the LLRF block still sees 500 MS/s IQ.
for _board in ("LBL208", "ZCU208"):
    _als = ol_configs[f"ALS_LLRF_{_board}"]
    ol_configs[f"ALS_LLRF_CORE_{_board}"] = {
        **_als,
        "bitfile_name": files(overlays).joinpath(f"{_board.lower()}/als_llrf_core_mts.bit"),
        "sampling_rate_hz": {"adc": 5.0e9, "dac": 5.0e9},
        "clk104_tcs": {
            **_als["clk104_tcs"],
            "lmxadc_tcs": files(clk104).joinpath("LMX2594_5G.tcs"),
            "lmxdac_tcs": files(clk104).joinpath("LMX2594_5G.tcs"),
        },
        # MTS target latencies in converter samples, multiples of the 10x factor. The LBL208's minimums are ADC 100
        # and DAC 400 (the same on two loads); the targets keep a margin.
        "rfdc": {
            **_als["rfdc"],
            "adc_decimation_factor": 10,
            "dac_interpolation_factor": 10,
            "mts": {"mts_adc_target_latency": 130, "mts_dac_target_latency": 420},
        },
        # the front-panel menu (drivers/fp_gui.py) uses axil_llrf's PV names, which the core's IOC does not have
        "front_panel_gui": False,
    }

# llrf_mts_5g (designs/ZCU208/llrf_mts_5g): als_llrf_core_mts with the wave_gen / wave_cap memories of mimo_mts_5g, for
# pulses up to 30 us (8192 rows: 33 us at 500 MS/s). The converters, clocks and MTS targets are those of the pilot.
ol_configs["LLRF_5G_ZCU208"] = {
    **ol_configs["ALS_LLRF_CORE_ZCU208"],
    "bitfile_name": files(overlays).joinpath("zcu208/llrf_mts_5g.bit"),
}
