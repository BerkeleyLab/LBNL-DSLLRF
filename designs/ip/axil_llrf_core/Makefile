# axil_llrf_core: the LLRF block of als_llrf_mts on llrf_core_ip from uspas_llrf (plan step 19e).
# Needs uspas_llrf_core installed (`uspas-llrf-core` on PATH), so it is not under ../tb, which CI runs.
# See README.md.
include ../../../dir_list.mk

IP       = ip
GEN_ARGS = --prefix ulc_ --io axis --n-in 8 --samp-in 2 --samp-out 4 --cbuf-aw 13 --bedrock $(abspath $(BEDROCK_DIR))

COCOTB_TOPLEVEL      = axil_llrf_core
COCOTB_TEST_MODULES  = test_axil_llrf_core
VERILOG_SOURCES     += $(RTL_DIR)/axil_llrf_core.v $(BEDROCK_DIR)/dsp/reg_tech_cdc.v
# the IP's file list (paths relative to it) and the core's lint waivers
COMPILE_ARGS        += $(IP)/rtl/core/lint_waivers.vlt -F $(IP)/llrf_core_ip.f
CUSTOM_COMPILE_DEPS += $(IP)/llrf_core_ip.f

# small buffers for the simulation
export PARAM_CBUF_AW    := 6
export PARAM_SIG_BUF_AW := 6

include ../tb/cocotb_inc.mk

$(IP)/llrf_core_ip.f:
	uspas-llrf-core gen --force $(GEN_ARGS) -o $(IP)

.PHONY: ip
ip: $(IP)/llrf_core_ip.f

clean::
	rm -rf $(IP)
