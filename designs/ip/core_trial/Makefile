# llrf_core from uspas_llrf, as the IP `uspas-llrf-core gen` writes, in this
# repository's cocotb flow: a trial (uspas_llrf plan step 21a), not part of a
# design or of CI. See README.md.
include ../../../dir_list.mk

IP       = ip
GEN_ARGS = --io axis --n-in 1 --samp-in 16 --samp-out 16 --f-dsp-hz 250000000 \
           --bedrock $(abspath $(BEDROCK_DIR))

COCOTB_TOPLEVEL      = llrf_core_ip
COCOTB_TEST_MODULES  = test_core_trial
# the IP's file list (paths relative to it) and the core's lint waivers
COMPILE_ARGS        += $(IP)/rtl/core/lint_waivers.vlt -F $(IP)/llrf_core_ip.f
CUSTOM_COMPILE_DEPS += $(IP)/llrf_core_ip.f

# small buffers for the simulation
export PARAM_CBUF_AW    := 6
export PARAM_SIG_BUF_AW := 6

include ../tb/cocotb_inc.mk

$(IP)/llrf_core_ip.f:
	uspas-llrf-core gen --force $(GEN_ARGS) -o $(IP)

.PHONY: ip lint
ip: $(IP)/llrf_core_ip.f

lint: $(IP)/llrf_core_ip.f
	verilator --lint-only -Wno-TIMESCALEMOD -Wno-PINCONNECTEMPTY --top-module llrf_core_ip \
		$(IP)/rtl/core/lint_waivers.vlt -F $(IP)/llrf_core_ip.f

clean::
	rm -rf $(IP)
