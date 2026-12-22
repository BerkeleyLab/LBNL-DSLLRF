`timescale 1ns / 1ps

// One DAC's source select of the LLRF overlays: the DAC's waveform stream (wave_gen) plus the LLRF core's drive 0 or 1,
// or no drive. Instantiate it once per DAC; the select comes from a register (dac_src).
//   src = 0: wave only    1: wave + drive 0    2: wave + drive 1    3: wave only (reserved)
// All streams carry SAMP_NUM signed SAMP_DW-bit samples per beat (I and Q interleaved at one I/Q sample per clock),
// and the sum saturates. The output is valid while the waveform or the selected drive is, a stream that is not valid
// counting as zero: the drive reaches the DAC between waveform playbacks too (the wave_gen in single mode is valid
// only while it plays), so a CW drive is continuous; with no drive selected the output follows the waveform's gaps.
// The output is registered; a drive that is not selected does not stall the stream.
module dac_drive_sel #(
    parameter integer SAMP_DW = 16,
    parameter integer SAMP_NUM = 2
) (
    (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 axis_aclk CLK" *)
    (* X_INTERFACE_PARAMETER = "ASSOCIATED_BUSIF m_axis:s_wave_axis:s_drv0_axis:s_drv1_axis, ASSOCIATED_RESET axis_aresetn" *)
    input wire axis_aclk,
    (* X_INTERFACE_INFO = "xilinx.com:signal:reset:1.0 axis_aresetn RST" *)
    input wire axis_aresetn,

    input wire [1:0] src,

    input wire [SAMP_DW*SAMP_NUM-1:0] s_wave_axis_tdata,
    input wire s_wave_axis_tvalid,
    output wire s_wave_axis_tready,

    input wire [SAMP_DW*SAMP_NUM-1:0] s_drv0_axis_tdata,
    input wire s_drv0_axis_tvalid,
    output wire s_drv0_axis_tready,

    input wire [SAMP_DW*SAMP_NUM-1:0] s_drv1_axis_tdata,
    input wire s_drv1_axis_tvalid,
    output wire s_drv1_axis_tready,

    output reg [SAMP_DW*SAMP_NUM-1:0] m_axis_tdata,
    output reg m_axis_tvalid,
    input wire m_axis_tready
);

    wire use0 = src == 2'd1;
    wire use1 = src == 2'd2;
    wire drv_valid = use0 ? s_drv0_axis_tvalid : use1 ? s_drv1_axis_tvalid : 1'b0;
    wire [SAMP_DW*SAMP_NUM-1:0] drv = !drv_valid ? {SAMP_DW*SAMP_NUM{1'b0}} : use0 ? s_drv0_axis_tdata : s_drv1_axis_tdata;
    wire [SAMP_DW*SAMP_NUM-1:0] wave = s_wave_axis_tvalid ? s_wave_axis_tdata : {SAMP_DW*SAMP_NUM{1'b0}};

    localparam signed [SAMP_DW:0] MAX = (1 << (SAMP_DW-1)) - 1;
    localparam signed [SAMP_DW:0] MIN = -(1 << (SAMP_DW-1));

    integer i;
    reg signed [SAMP_DW:0] sum;
    always @(posedge axis_aclk) begin
        if (!axis_aresetn) begin
            m_axis_tvalid <= 1'b0;
            m_axis_tdata <= {SAMP_DW*SAMP_NUM{1'b0}};
        end else begin
            m_axis_tvalid <= s_wave_axis_tvalid || drv_valid;
            for (i = 0; i < SAMP_NUM; i = i + 1) begin
                sum = $signed(wave[i*SAMP_DW +: SAMP_DW]) + $signed(drv[i*SAMP_DW +: SAMP_DW]);
                m_axis_tdata[i*SAMP_DW +: SAMP_DW] <= sum > MAX ? MAX[SAMP_DW-1:0] : sum < MIN ? MIN[SAMP_DW-1:0] : sum[SAMP_DW-1:0];
            end
        end
    end

    // Streams that are not selected are consumed (their source is free-running).
    assign s_wave_axis_tready = m_axis_tready;
    assign s_drv0_axis_tready = use0 ? m_axis_tready : 1'b1;
    assign s_drv1_axis_tready = use1 ? m_axis_tready : 1'b1;
endmodule
