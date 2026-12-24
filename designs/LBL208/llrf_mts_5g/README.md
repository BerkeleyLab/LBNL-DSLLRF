# LLRF MTS 5 GS/s overlay (LBL208)

The ZCU208 `llrf_mts_5g` overlay (`designs/ZCU208/llrf_mts_5g`, with the design notes) built for the LBL208: same
block design script, RTL, core and Makefile, with `BOARD = lbl208` and the LBL208 constraints (PL_SYSREF input delay
0.381 ns shorter, as in the other LBL208 overlays).

- CLK104A: `LMK04828_500M_CLKin0_DIST.tcs`, `LMX2594_5G.tcs` (configuration `ALS_LLRF_LBL208`)
- Analog front end: `ol.ffe` (`mimo_mts/drivers/frontend_control.py`). Every overlay load sets all attenuators to
  31.5 dB, so lower those of the cabled channels before looking for a signal.
- IOC: `sudo -E llrf-lbl208-ioc`, PV prefix `ALS_LLRF_LBL208`. It boots on the EVR trigger;
  without an EVR fiber set `rf_control:trig_src` to `Int`.

Needs Vivado 2022.1 and `uspas-llrf-core` on `PATH`:

    cd designs/LBL208/llrf_mts_5g && make all

Tests on the board, with the DAC6 to ADC7 loopback:

    # overlay and core, no IOC running
    sudo -E python3 mimo_mts/tests/test_llrf5g.py --config ALS_LLRF_LBL208 --pairs 6:7 --atten 4:0=20,4:1=2
    # through the IOC
    python3 mimo_mts/tests/test_ioc_llrf5g.py --prefix ALS_LLRF_LBL208 --dac 6 --adc 7 --trig-src Int \
        --atten ADC7:att0=20,ADC7:att1=2
