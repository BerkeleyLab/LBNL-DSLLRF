`timescale 1ns / 1ps
`default_nettype none

// LLRF block of als_llrf_mts built on llrf_core_ip, the IP that `uspas-llrf-core gen` writes from uspas_llrf
// (plan step 19e). The IP is generated with --prefix ulc_, so its modules (pulse_gen, dsp_core and bedrock
// copies among them) do not clash with this repository's. It has the ports of axil_llrf, so the block design keeps its connections; the IP replaces
// axil_rf_control and llrf_dsp (dsp_core, pulse_gen, averager, interpolator and the permit logic).
//
// The IP must be generated for the stream widths of the parameters:
//   uspas-llrf-core gen --prefix ulc_ --io axis --n-in 1 --samp-in S_AXIS_SAMP_NUM --samp-out M_AXIS_SAMP_NUM \
//       --bedrock ...
//
// AXI4-Lite, 21-bit byte address:
//   0x00000-0xfffff  llrf_core_ip, register map in its gen/llrf_shell.json (word addresses)
//   0x100000         ff_length: rows the feed-forward table (transmitter dac_streamer) plays after a trigger
//   0x100004         dac_src: 2 bits per DAC (bits 2n+1:2n of DAC n), the drive that DAC adds to its waveform:
//                    0 none, 1 drive 0, 2 drive 1 (dac_drive_sel); 0 at reset
//   0x100008         sync_ctrl, the bit positions of axil_rf_control's dac_enable: bit 2 cw_apply, bit 3 capture_arm;
//                    a 0 to 1 write of a bit pulses the output for one clock (all DACs / all captures at once); reads
//                    back the bits written
//
// Signals to and from the block design:
//   m_axis, m1_axis  drive 0 and drive 1 streams
//   dac_src          the dac_src register, to the dac_drive_sel of each DAC
//   cw_apply         pulse, sync_ctrl bit 2: applies the staged mode / CW value of every wave_gen
//   capture_arm      pulse, sync_ctrl bit 3: arms every axi_wave_cap (arm_all); the captures then start on trigger_out
//   trigger_out      the core's wave_trig: its trigger source (wave_trig_sel) after trigger_delay
//   rf_permit_out    loop 0's drive enable (drive_enable[0]: soft_drive0_enable and the permits), one clock
//                    later; enables the feed-forward table
//   pulse_enable_out drive 0 is in its pulse (pulse_dval)
//   pulse_length     ff_length
//   ext_trigger_in   level, synchronized here; evr_trigger_in, a dsp_clk strobe; rf_permit_in, asynchronous
module axil_llrf_core #(
    parameter integer AXI_DW = 32,
    parameter integer AXI_AW = 21,
    parameter integer SAMP_DW = 16,
    parameter integer S_AXIS_SAMP_NUM = 2,
    parameter integer M_AXIS_SAMP_NUM = 4,
    parameter integer CBUF_AW = 13,  // as the IP is generated (--cbuf-aw); sets the map's circle_data window
    parameter integer SIG_BUF_AW = 11,
    parameter integer N_DAC = 8,  // DACs with a dac_src field (at most 16)
    parameter integer N_RX = 1  // receive channels in use, 1 to 8 (I and Q streams s0..s(2*N_RX-1)); the IP is generated with --n-in 8
) (
    (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 clk CLK" *)
    (* X_INTERFACE_PARAMETER = "ASSOCIATED_BUSIF s_axi:m_axis:m1_axis:s0_axis:s1_axis:s2_axis:s3_axis:s4_axis:s5_axis:s6_axis:s7_axis:s8_axis:s9_axis:s10_axis:s11_axis:s12_axis:s13_axis:s14_axis:s15_axis, ASSOCIATED_RESET s_axi_aresetn" *)
    input wire clk,
    (* X_INTERFACE_INFO = "xilinx.com:signal:reset:1.0 resetn RST" *)
    input wire s_axi_aresetn,

    input wire [AXI_AW-1:0] s_axi_awaddr,
    input wire s_axi_awvalid,
    output wire s_axi_awready,
    input wire [AXI_DW-1:0] s_axi_wdata,
    input wire [(AXI_DW/8)-1:0] s_axi_wstrb,
    input wire s_axi_wvalid,
    output wire s_axi_wready,
    output wire [1:0] s_axi_bresp,
    output wire s_axi_bvalid,
    input wire s_axi_bready,
    input wire [AXI_AW-1:0] s_axi_araddr,
    input wire s_axi_arvalid,
    output wire s_axi_arready,
    output wire [AXI_DW-1:0] s_axi_rdata,
    output wire [1:0] s_axi_rresp,
    output wire s_axi_rvalid,
    input wire s_axi_rready,

    // receive channel, base band, I and Q
    input wire [SAMP_DW * S_AXIS_SAMP_NUM-1:0] s0_axis_tdata,
    input wire s0_axis_tvalid,
    output wire s0_axis_tready,
    input wire [SAMP_DW * S_AXIS_SAMP_NUM-1:0] s1_axis_tdata,
    input wire s1_axis_tvalid,
    output wire s1_axis_tready,
    // channels 1 to 7 (streams s2 to s15; the core always has 8, those at or above N_RX see tvalid low)
    input wire [SAMP_DW * S_AXIS_SAMP_NUM-1:0] s2_axis_tdata,
    input wire s2_axis_tvalid,
    output wire s2_axis_tready,
    input wire [SAMP_DW * S_AXIS_SAMP_NUM-1:0] s3_axis_tdata,
    input wire s3_axis_tvalid,
    output wire s3_axis_tready,
    input wire [SAMP_DW * S_AXIS_SAMP_NUM-1:0] s4_axis_tdata,
    input wire s4_axis_tvalid,
    output wire s4_axis_tready,
    input wire [SAMP_DW * S_AXIS_SAMP_NUM-1:0] s5_axis_tdata,
    input wire s5_axis_tvalid,
    output wire s5_axis_tready,
    input wire [SAMP_DW * S_AXIS_SAMP_NUM-1:0] s6_axis_tdata,
    input wire s6_axis_tvalid,
    output wire s6_axis_tready,
    input wire [SAMP_DW * S_AXIS_SAMP_NUM-1:0] s7_axis_tdata,
    input wire s7_axis_tvalid,
    output wire s7_axis_tready,
    input wire [SAMP_DW * S_AXIS_SAMP_NUM-1:0] s8_axis_tdata,
    input wire s8_axis_tvalid,
    output wire s8_axis_tready,
    input wire [SAMP_DW * S_AXIS_SAMP_NUM-1:0] s9_axis_tdata,
    input wire s9_axis_tvalid,
    output wire s9_axis_tready,
    input wire [SAMP_DW * S_AXIS_SAMP_NUM-1:0] s10_axis_tdata,
    input wire s10_axis_tvalid,
    output wire s10_axis_tready,
    input wire [SAMP_DW * S_AXIS_SAMP_NUM-1:0] s11_axis_tdata,
    input wire s11_axis_tvalid,
    output wire s11_axis_tready,
    input wire [SAMP_DW * S_AXIS_SAMP_NUM-1:0] s12_axis_tdata,
    input wire s12_axis_tvalid,
    output wire s12_axis_tready,
    input wire [SAMP_DW * S_AXIS_SAMP_NUM-1:0] s13_axis_tdata,
    input wire s13_axis_tvalid,
    output wire s13_axis_tready,
    input wire [SAMP_DW * S_AXIS_SAMP_NUM-1:0] s14_axis_tdata,
    input wire s14_axis_tvalid,
    output wire s14_axis_tready,
    input wire [SAMP_DW * S_AXIS_SAMP_NUM-1:0] s15_axis_tdata,
    input wire s15_axis_tvalid,
    output wire s15_axis_tready,

    // drive, base band, I/Q interleaved
    output wire [SAMP_DW * M_AXIS_SAMP_NUM-1:0] m_axis_tdata,
    output wire m_axis_tvalid,
    input wire m_axis_tready,

    // drive 1
    output wire [SAMP_DW * M_AXIS_SAMP_NUM-1:0] m1_axis_tdata,
    output wire m1_axis_tvalid,  // free-running: no tready, the core's drive1 stream is always ready

    output wire [2*N_DAC-1:0] dac_src,
    output wire cw_apply,
    output wire capture_arm,

    output wire trigger_out,
    output wire rf_permit_out,
    output wire pulse_enable_out,
    output wire [15:0] pulse_length,
    input wire ext_trigger_in,
    input wire evr_trigger_in,
    input wire rf_permit_in
);

    localparam integer CORE_AW = 20;  // the IP's byte address width

    // ------------------------------------------------------------------
    // AXI4-Lite split: address bit CORE_AW selects the shell registers.
    // One write and one read in flight; the target is taken from the
    // address and held until the response handshake.
    // ------------------------------------------------------------------
    wire c_awready, c_wready, c_bvalid, c_arready, c_rvalid;
    wire [1:0] c_bresp, c_rresp;
    wire [AXI_DW-1:0] c_rdata;
    wire h_awready, h_wready, h_arready;
    reg h_bvalid = 1'b0, h_rvalid = 1'b0;
    reg [AXI_DW-1:0] h_rdata = 0;

    reg w_act = 1'b0, w_sel = 1'b0, aw_done = 1'b0, w_done = 1'b0;
    wire w_on = w_act | s_axi_awvalid;
    wire w_cur = w_act ? w_sel : s_axi_awaddr[CORE_AW];
    wire aw_fwd = s_axi_awvalid & ~aw_done;
    wire w_fwd = s_axi_wvalid & w_on & ~w_done;
    assign s_axi_awready = ~aw_done & (w_cur ? h_awready : c_awready);
    assign s_axi_wready = w_on & ~w_done & (w_cur ? h_wready : c_wready);
    assign s_axi_bvalid = w_act & (w_sel ? h_bvalid : c_bvalid);
    assign s_axi_bresp = w_sel ? 2'b00 : c_bresp;
    wire aw_hs = s_axi_awvalid & s_axi_awready;
    wire w_hs = s_axi_wvalid & s_axi_wready;
    wire b_hs = s_axi_bvalid & s_axi_bready;

    always @(posedge clk) begin
        if (!s_axi_aresetn) begin
            {w_act, aw_done, w_done} <= 3'b0;
        end else if (b_hs) begin
            {w_act, aw_done, w_done} <= 3'b0;
        end else begin
            if (aw_fwd && !w_act) begin
                w_act <= 1'b1;
                w_sel <= s_axi_awaddr[CORE_AW];
            end
            if (aw_hs) aw_done <= 1'b1;
            if (w_hs) w_done <= 1'b1;
        end
    end

    reg r_act = 1'b0, r_sel = 1'b0, ar_done = 1'b0;
    wire r_cur = r_act ? r_sel : s_axi_araddr[CORE_AW];
    wire ar_fwd = s_axi_arvalid & ~ar_done;
    assign s_axi_arready = ~ar_done & (r_cur ? h_arready : c_arready);
    assign s_axi_rvalid = r_act & (r_sel ? h_rvalid : c_rvalid);
    assign s_axi_rdata = r_sel ? h_rdata : c_rdata;
    assign s_axi_rresp = r_sel ? 2'b00 : c_rresp;
    wire ar_hs = s_axi_arvalid & s_axi_arready;
    wire r_hs = s_axi_rvalid & s_axi_rready;

    always @(posedge clk) begin
        if (!s_axi_aresetn) begin
            {r_act, ar_done} <= 2'b0;
        end else if (r_hs) begin
            {r_act, ar_done} <= 2'b0;
        end else begin
            if (ar_fwd && !r_act) begin
                r_act <= 1'b1;
                r_sel <= s_axi_araddr[CORE_AW];
            end
            if (ar_hs) ar_done <= 1'b1;
        end
    end

    // ------------------------------------------------------------------
    // Shell registers (word 0: ff_length, word 1: dac_src, word 2: sync_ctrl; others read 0)
    // ------------------------------------------------------------------
    reg [15:0] ff_length = 16'd0;
    reg [2*N_DAC-1:0] dac_src_r = {2*N_DAC{1'b0}};
    reg [3:2] sync_r = 2'b00, sync_d = 2'b00;
    reg [CORE_AW-3:0] h_waddr = 0;
    reg [AXI_DW-1:0] h_wdata = 0;
    reg h_aw = 1'b0, h_w = 1'b0;  // address, data taken
    assign h_awready = ~h_aw & ~h_bvalid;
    assign h_wready = ~h_w & ~h_bvalid;
    assign h_arready = ~h_rvalid;
    wire h_aw_now = h_aw | (aw_hs & w_cur);
    wire h_w_now = h_w | (w_hs & w_cur);
    wire [CORE_AW-3:0] h_waddr_now = h_aw ? h_waddr : s_axi_awaddr[CORE_AW-1:2];
    wire [AXI_DW-1:0] h_wdata_now = h_w ? h_wdata : s_axi_wdata;

    always @(posedge clk) begin
        if (!s_axi_aresetn) begin
            {h_aw, h_w, h_bvalid, h_rvalid} <= 4'b0;
            ff_length <= 16'd0;
            dac_src_r <= {2*N_DAC{1'b0}};
            sync_r <= 2'b00;
        end else begin
            if (aw_hs && w_cur) h_waddr <= s_axi_awaddr[CORE_AW-1:2];
            if (w_hs && w_cur) h_wdata <= s_axi_wdata;
            if (h_aw_now && h_w_now && !h_bvalid) begin
                if (h_waddr_now == 0) ff_length <= h_wdata_now[15:0];
                if (h_waddr_now == 1) dac_src_r <= h_wdata_now[2*N_DAC-1:0];
                if (h_waddr_now == 2) sync_r <= h_wdata_now[3:2];
                {h_aw, h_w, h_bvalid} <= 3'b001;
            end else begin
                h_aw <= h_aw_now;
                h_w <= h_w_now;
            end
            if (b_hs && w_sel) h_bvalid <= 1'b0;
            if (ar_hs && r_cur) begin
                h_rdata <= s_axi_araddr[CORE_AW-1:2] == 0 ? {{AXI_DW - 16{1'b0}}, ff_length}
                         : s_axi_araddr[CORE_AW-1:2] == 1 ? {{AXI_DW - 2*N_DAC{1'b0}}, dac_src_r}
                         : s_axi_araddr[CORE_AW-1:2] == 2 ? {{AXI_DW - 4{1'b0}}, sync_r, 2'b00} : {AXI_DW{1'b0}};
                h_rvalid <= 1'b1;
            end else if (r_hs && r_sel) begin
                h_rvalid <= 1'b0;
            end
        end
    end
    assign pulse_length = ff_length;
    assign dac_src = dac_src_r;
    always @(posedge clk) sync_d <= sync_r;
    assign cw_apply = sync_r[2] & ~sync_d[2];
    assign capture_arm = sync_r[3] & ~sync_d[3];

    // ------------------------------------------------------------------
    // The core
    // ------------------------------------------------------------------
    wire ext_trigger;
    reg_tech_cdc ext_trigger_cdc (.C(clk), .I(ext_trigger_in), .O(ext_trigger));

    wire [1:0] drive_enable;
    wire [1:0] pulse_dval;

    ulc_llrf_core_ip #(
        .CBUF_AW(CBUF_AW),
        .SIG_BUF_AW(SIG_BUF_AW)
    ) core (
        .lb_clk(clk),
        .s_axi_aresetn(s_axi_aresetn),
        .s_axi_awaddr(s_axi_awaddr[CORE_AW-1:0]),
        .s_axi_awvalid(aw_fwd & ~w_cur),
        .s_axi_awready(c_awready),
        .s_axi_wdata(s_axi_wdata),
        .s_axi_wstrb(s_axi_wstrb),
        .s_axi_wvalid(w_fwd & ~w_cur),
        .s_axi_wready(c_wready),
        .s_axi_bresp(c_bresp),
        .s_axi_bvalid(c_bvalid),
        .s_axi_bready(s_axi_bready & w_act & ~w_sel),
        .s_axi_araddr(s_axi_araddr[CORE_AW-1:0]),
        .s_axi_arvalid(ar_fwd & ~r_cur),
        .s_axi_arready(c_arready),
        .s_axi_rdata(c_rdata),
        .s_axi_rresp(c_rresp),
        .s_axi_rvalid(c_rvalid),
        .s_axi_rready(s_axi_rready & r_act & ~r_sel),
        .dsp_clk(clk),
        .s_axis_rx0_i_tdata(s0_axis_tdata),
        .s_axis_rx0_i_tvalid(s0_axis_tvalid),
        .s_axis_rx0_i_tready(s0_axis_tready),
        .s_axis_rx0_q_tdata(s1_axis_tdata),
        .s_axis_rx0_q_tvalid(s1_axis_tvalid),
        .s_axis_rx0_q_tready(s1_axis_tready),
        .s_axis_rx1_i_tdata(s2_axis_tdata),
        .s_axis_rx1_i_tvalid(s2_axis_tvalid && (N_RX > 1)),
        .s_axis_rx1_i_tready(s2_axis_tready),
        .s_axis_rx1_q_tdata(s3_axis_tdata),
        .s_axis_rx1_q_tvalid(s3_axis_tvalid && (N_RX > 1)),
        .s_axis_rx1_q_tready(s3_axis_tready),
        .s_axis_rx2_i_tdata(s4_axis_tdata),
        .s_axis_rx2_i_tvalid(s4_axis_tvalid && (N_RX > 2)),
        .s_axis_rx2_i_tready(s4_axis_tready),
        .s_axis_rx2_q_tdata(s5_axis_tdata),
        .s_axis_rx2_q_tvalid(s5_axis_tvalid && (N_RX > 2)),
        .s_axis_rx2_q_tready(s5_axis_tready),
        .s_axis_rx3_i_tdata(s6_axis_tdata),
        .s_axis_rx3_i_tvalid(s6_axis_tvalid && (N_RX > 3)),
        .s_axis_rx3_i_tready(s6_axis_tready),
        .s_axis_rx3_q_tdata(s7_axis_tdata),
        .s_axis_rx3_q_tvalid(s7_axis_tvalid && (N_RX > 3)),
        .s_axis_rx3_q_tready(s7_axis_tready),
        .s_axis_rx4_i_tdata(s8_axis_tdata),
        .s_axis_rx4_i_tvalid(s8_axis_tvalid && (N_RX > 4)),
        .s_axis_rx4_i_tready(s8_axis_tready),
        .s_axis_rx4_q_tdata(s9_axis_tdata),
        .s_axis_rx4_q_tvalid(s9_axis_tvalid && (N_RX > 4)),
        .s_axis_rx4_q_tready(s9_axis_tready),
        .s_axis_rx5_i_tdata(s10_axis_tdata),
        .s_axis_rx5_i_tvalid(s10_axis_tvalid && (N_RX > 5)),
        .s_axis_rx5_i_tready(s10_axis_tready),
        .s_axis_rx5_q_tdata(s11_axis_tdata),
        .s_axis_rx5_q_tvalid(s11_axis_tvalid && (N_RX > 5)),
        .s_axis_rx5_q_tready(s11_axis_tready),
        .s_axis_rx6_i_tdata(s12_axis_tdata),
        .s_axis_rx6_i_tvalid(s12_axis_tvalid && (N_RX > 6)),
        .s_axis_rx6_i_tready(s12_axis_tready),
        .s_axis_rx6_q_tdata(s13_axis_tdata),
        .s_axis_rx6_q_tvalid(s13_axis_tvalid && (N_RX > 6)),
        .s_axis_rx6_q_tready(s13_axis_tready),
        .s_axis_rx7_i_tdata(s14_axis_tdata),
        .s_axis_rx7_i_tvalid(s14_axis_tvalid && (N_RX > 7)),
        .s_axis_rx7_i_tready(s14_axis_tready),
        .s_axis_rx7_q_tdata(s15_axis_tdata),
        .s_axis_rx7_q_tvalid(s15_axis_tvalid && (N_RX > 7)),
        .s_axis_rx7_q_tready(s15_axis_tready),
        .m_axis_drive0_tdata(m_axis_tdata),
        .m_axis_drive0_tvalid(m_axis_tvalid),
        .m_axis_drive0_tready(m_axis_tready),
        .m_axis_drive1_tdata(m1_axis_tdata),
        .m_axis_drive1_tvalid(m1_axis_tvalid),
        .m_axis_drive1_tready(1'b1),
        .ext_trigger(ext_trigger),
        .evr_trig(evr_trigger_in),
        .evr_timestamp(64'd0),
        .wave_trig(trigger_out),
        .drive_permit(rf_permit_in),
        .slow_permit(1'b1),
        .arc_permit(3'b111),
        .fast_permit(),
        .drive_enable(drive_enable),
        .hpa_permit(),
        .arc_test(),
        .arc_reset(),
        .drive_arm(2'b11),  // each loop's drive is gated by its soft_driveN_enable
        .pulse_dval(pulse_dval)
    );

    // registered: drive_enable comes through the core's interlock logic, and rf_permit_out fans out to the
    // transmitter's dac_streamer and its URAMs
    reg rf_permit_r = 1'b0;
    always @(posedge clk) rf_permit_r <= drive_enable[0];
    assign rf_permit_out = rf_permit_r;
    assign pulse_enable_out = pulse_dval[0];

endmodule

`default_nettype wire
