# als_llrf_core_mts: als_llrf_mts with its LLRF block (axil_llrf) replaced by axil_llrf_core, which is built on
# llrf_core_ip from uspas_llrf (plan step 19e). Needs uspas_llrf_core installed (`uspas-llrf-core` on PATH).
# See README.md.
include ../../../dir_list.mk

OVERLAY  = als_llrf_core_mts
BOARD    = zcu208
# als_llrf_mts, for its EVR GTY script (the same on both boards)
BASE_DIR = $(DESIGNS_DIR)/ZCU208/als_llrf_mts

RTL_SRC  = $(RTL_DIR)/adc_capture.v
RTL_SRC	+= $(RTL_DIR)/dac_streamer.v
RTL_SRC	+= $(RTL_DIR)/axil_llrf_core.v
RTL_SRC	+= $(RTL_DIR)/axis_adder.v
RTL_SRC	+= $(RTL_DIR)/axil_csr.v
RTL_SRC	+= $(RTL_DIR)/axil_evr.v
RTL_SRC += $(RTL_DIR)/pulse_gen.v
RTL_SRC += $(RTL_DIR)/frontend_control_axi.v
RTL_SRC += $(RTL_DIR)/ui_board_hard_axi.v
RTL_SRC += $(RTL_DIR)/ui_board_hard_axi_m_init.init
RTL_SRC += $(BEDROCK_DIR)/serial_io/EVG_EVR/evr_gt_wrapper.v
RTL_SRC += $(BEDROCK_DIR)/serial_io/EVG_EVR/evrSROC.v
RTL_SRC += $(BEDROCK_DIR)/serial_io/EVG_EVR/timing_core.v
RTL_SRC += $(BEDROCK_DIR)/dsp/freq_count.v $(BEDROCK_DIR)/dsp/freq_gcount.v
RTL_SRC += $(BEDROCK_DIR)/serial_io/EVG_EVR/tinyEVR.v $(BEDROCK_DIR)/serial_io/EVG_EVR/evr_ts_cdc.v
RTL_SRC += $(BEDROCK_DIR)/dsp/data_xdomain.v $(BEDROCK_DIR)/dsp/flag_xdomain.v $(BEDROCK_DIR)/dsp/reg_tech_cdc.v

# The IP, generated for the streams the block design gives the LLRF block (S_AXIS_SAMP_NUM=2, M_AXIS_SAMP_NUM=4),
# with its modules renamed (ulc_*) so they don't clash with pulse_gen, dsp_core and the bedrock files above.
CORE_IP   = core_ip
CORE_ARGS = --prefix ulc_ --io axis --n-in 1 --samp-in 2 --samp-out 4 --cbuf-aw 13 --bedrock $(abspath $(BEDROCK_DIR))
# core_ip.mk lists the IP's files; make generates the IP and restarts when it is missing
ifeq ($(filter clean,$(MAKECMDGOALS)),)
include core_ip.mk
endif
RTL_SRC += $(CORE_SRC)

IP_SCRIPTS = $(BASE_DIR)/create_evr_gty.tcl

include $(SCRIPT_DIR)/common.mk

# the board's als_llrf_mts constraints, with the block design's instance renamed (als_llrf_mts_i)
$(OVERLAY).xdc: ../als_llrf_mts/als_llrf_mts.xdc
	sed 's|als_llrf_mts_i/|als_llrf_core_mts_i/|g' $< > $@

core_ip.mk:
	uspas-llrf-core gen --force $(CORE_ARGS) -o $(CORE_IP)
	sed -n '/^[^#+]/s|^|CORE_SRC += $(CORE_IP)/|p' $(CORE_IP)/llrf_core_ip.f > $@

clean::
	rm -rf $(CORE_IP) core_ip.mk $(OVERLAY).xdc
