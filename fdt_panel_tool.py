#!/usr/bin/env python3
"""Pure-Python FDT parser for SM8750 warsaw:
1. Generates QCOM-UEFI DisplayDxe Panel XML for p12x_42_02_0a_dsc_cmd (matching tools/dts2panelxml.py).
2. Audits key hardware nodes & compares them with annibale (K90 standard).
"""
import os
import struct
import sys

FDT_MAGIC = 0xD00DFEED
FDT_BEGIN_NODE = 1
FDT_END_NODE = 2
FDT_PROP = 3
FDT_NOP = 4
FDT_END = 9


def parse_fdt(data: bytes) -> dict:
    (
        magic,
        totalsize,
        off_dt_struct,
        off_dt_strings,
        off_mem_rsvmap,
        version,
        last_comp_version,
        boot_cpuid_phys,
        size_dt_strings,
        size_dt_struct,
    ) = struct.unpack_from(">10I", data, 0)
    if magic != FDT_MAGIC:
        raise ValueError(f"Bad FDT magic: {magic:#x}")

    def get_str(off: int) -> str:
        s = off_dt_strings + off
        e = data.index(b"\x00", s)
        return data[s:e].decode("utf-8", errors="replace")

    pos = off_dt_struct
    end = off_dt_struct + size_dt_struct
    stack = []
    root = None

    while pos < end:
        (token,) = struct.unpack_from(">I", data, pos)
        pos += 4
        if token == FDT_BEGIN_NODE:
            nul = data.index(b"\x00", pos)
            name = data[pos:nul].decode("utf-8", errors="replace")
            pos = (nul + 4) & ~3
            node = {"_name": name, "_props": {}, "_children": {}}
            if stack:
                stack[-1]["_children"][name] = node
            else:
                root = node
            stack.append(node)
        elif token == FDT_END_NODE:
            stack.pop()
        elif token == FDT_PROP:
            length, nameoff = struct.unpack_from(">II", data, pos)
            pos += 8
            val = data[pos : pos + length]
            pos = (pos + length + 3) & ~3
            stack[-1]["_props"][get_str(nameoff)] = val
        elif token == FDT_NOP:
            continue
        elif token == FDT_END:
            break
        else:
            raise ValueError(f"Unknown FDT token {token} at {pos - 4:#x}")

    return root


def get_node(root: dict, path: str):
    cur = root
    for part in path.strip("/").split("/"):
        if not part:
            continue
        cur = cur["_children"].get(part)
        if cur is None:
            return None
    return cur


def u32(node: dict, prop: str, default=None):
    b = node["_props"].get(prop)
    if b is None or len(b) < 4:
        return default
    return struct.unpack_from(">I", b, 0)[0]


def u32_list(node: dict, prop: str):
    b = node["_props"].get(prop, b"")
    return [struct.unpack_from(">I", b, i)[0] for i in range(0, len(b) - (len(b) % 4), 4)]


def cstr(node: dict, prop: str, default=""):
    b = node["_props"].get(prop)
    if b is None:
        return default
    return b.rstrip(b"\x00").replace(b"\x00", b", ").decode("utf-8", errors="replace")


def emit_cmds(bs: bytes):
    out, i = [], 0
    while i + 7 <= len(bs):
        typ = bs[i]
        delay = bs[i + 4] | (bs[i + 5] << 8)
        ln = bs[i + 6]
        data = bs[i + 7 : i + 7 + ln]
        if ln and typ:
            line = f"{typ:02X} " + " ".join(f"{x:02X}" for x in data)
            if delay:
                line += f" {delay}"
            out.append(" " + line)
        i += 7 + ln
    return out


def generate_panel_xml(root: dict, panel_node_name: str, timing_name: str, out_path: str, panel_xml_name: str):
    mdp = get_node(root, "/soc/qcom,mdss_mdp@ae00000")
    pnode = mdp["_children"][panel_node_name]
    timings = pnode["_children"]["qcom,mdss-dsi-display-timings"]
    tnode = timings["_children"][timing_name]

    w = u32(tnode, "qcom,mdss-dsi-panel-width")
    h = u32(tnode, "qcom,mdss-dsi-panel-height")
    hfp = u32(tnode, "qcom,mdss-dsi-h-front-porch", 64)
    hbp = u32(tnode, "qcom,mdss-dsi-h-back-porch", 64)
    hpw = u32(tnode, "qcom,mdss-dsi-h-pulse-width", 32)
    vfp = u32(tnode, "qcom,mdss-dsi-v-front-porch", 64)
    vbp = u32(tnode, "qcom,mdss-dsi-v-back-porch", 64)
    vpw = u32(tnode, "qcom,mdss-dsi-v-pulse-width", 32)
    fps = u32(tnode, "qcom,mdss-dsi-panel-framerate", 60)
    clk = u32(tnode, "qcom,mdss-dsi-panel-clockrate", 0)
    lanes = u32(pnode, "qcom,mdss-dsi-panic-lanes", 4) or 4
    dsc_w = u32(tnode, "qcom,mdss-dsc-slice-width", 0)
    dsc_h = u32(tnode, "qcom,mdss-dsc-slice-height", 0)
    dsc_ver = u32(tnode, "qcom,mdss-dsc-version", 0x11)
    dsc_bpp = u32(tnode, "qcom,mdss-dsc-bit-per-pixel", 0)
    dsc_slices_per_pkt = u32(tnode, "qcom,mdss-dsc-slice-per-pkt", 0)
    phy_timings = tnode["_props"].get("qcom,mdss-dsi-panel-phy-timings", b"")

    on_raw = tnode["_props"].get("qcom,mdss-dsi-on-command") or pnode["_props"].get("qcom,mdss-dsi-on-command", b"")
    on_cmds = emit_cmds(on_raw)
    refresh = fps << 16

    xml = f"""<?xml version='1.0' encoding='utf-8'?>
<PanelName>{panel_xml_name}</PanelName>
<PanelDescription>{panel_xml_name} dsc cmd panel ({w}*{h} @{fps}Hz dsi-timing, from warsaw live FDT)</PanelDescription>
<Group id='Active Timing'>
 <HorizontalActive>{w}</HorizontalActive>
 <HorizontalFrontPorch>{hfp}</HorizontalFrontPorch>
 <HorizontalBackPorch>{hbp}</HorizontalBackPorch>
 <HorizontalSyncPulse>{hpw}</HorizontalSyncPulse>
 <HorizontalSyncSkew>0</HorizontalSyncSkew>
 <HorizontalLeftBorder>0</HorizontalLeftBorder>
 <HorizontalRightBorder>0</HorizontalRightBorder>
 <VerticalActive>{h}</VerticalActive>
 <VerticalFrontPorch>{vfp}</VerticalFrontPorch>
 <VerticalBackPorch>{vbp}</VerticalBackPorch>
 <VerticalSyncPulse>{vpw}</VerticalSyncPulse>
 <VerticalSyncSkew>0</VerticalSyncSkew>
 <VerticalTopBorder>0</VerticalTopBorder>
 <VerticalBottomBorder>0</VerticalBottomBorder>
 <InvertDataPolarity>False</InvertDataPolarity>
 <InvertVsyncPolairty>False</InvertVsyncPolairty>
 <InvertHsyncPolarity>False</InvertHsyncPolarity>
 <BorderColor>0x0</BorderColor>
</Group>
<Group id='Display Interface'>
 <InterfaceType>9</InterfaceType>
 <InterfaceColorFormat>3</InterfaceColorFormat>
</Group>
<Group id='DSI Interface'>
 <DSIBitClockFrequency>{clk}</DSIBitClockFrequency>
 <DSIChannelId>2</DSIChannelId>
 <DSIVirtualId>0</DSIVirtualId>
 <DSIColorFormat>36</DSIColorFormat>
 <DSITrafficMode>1</DSITrafficMode>
 <DSILanes>{lanes}</DSILanes>
 <DSIRefreshRate>0x{refresh:x}</DSIRefreshRate>
 <DSISSCConfig>0</DSISSCConfig>
 <DSICmdSwapInterface>False</DSICmdSwapInterface>
 <DSICmdUsingTrigger>False</DSICmdUsingTrigger>
 <DSIEnableAutoRefresh>True</DSIEnableAutoRefresh>
 <DSIAutoRefreshFrameNumDiv>1</DSIAutoRefreshFrameNumDiv>
 <DSITECheckEnable>True</DSITECheckEnable>
 <DSITEUsingDedicatedTEPin>True</DSITEUsingDedicatedTEPin>
 <DSITEvSyncStartPos>{h}</DSITEvSyncStartPos>
 <DSITEvSyncInitVal>{h}</DSITEvSyncInitVal>
 <DSITEvSyncSelect>0</DSITEvSyncSelect>
 <DSIDSCEnable>True</DSIDSCEnable>
 <DSIDSCMajor>{dsc_ver >> 4}</DSIDSCMajor>
 <DSIDSCMinor>{dsc_ver & 0xF}</DSIDSCMinor>
 <DSIDSCScr>0</DSIDSCScr>
 <DSIDSCProfileID>0x0</DSIDSCProfileID>
 <DSIDSCSliceWidth>{dsc_w}</DSIDSCSliceWidth>
 <DSIDSCSliceHeight>{dsc_h}</DSIDSCSliceHeight>
 <DSIControllerMapping>
  00
 </DSIControllerMapping>
 <DSILP11AtInit>True</DSILP11AtInit>
</Group>
<DSIInitSequence>
{chr(10).join(on_cmds)}
</DSIInitSequence>
"""
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(xml)
    print(f"WROTE {out_path}")
    print(f"  {w}x{h} @{fps}Hz hfp/hbp/hpw={hfp}/{hbp}/{hpw} vfp/vbp/vpw={vfp}/{vbp}/{vpw}")
    print(f"  clk={clk} lanes={lanes} dsc={dsc_ver>>4}.{dsc_ver&0xf} slice={dsc_w}x{dsc_h} bpp={dsc_bpp} slices_per_pkt={dsc_slices_per_pkt}")
    print(f"  on-command raw={len(on_raw)} bytes -> {len(on_cmds)} XML cmds  phy_timings={len(phy_timings)} bytes")
    print(f"  panel-id={[hex(x) for x in u32_list(pnode, 'mi,panel-id')]}  bl-max={hex(u32(pnode, 'qcom,mdss-dsi-bl-max-level', 0))}")
    print(f"  reset-gpio={u32_list(pnode, 'qcom,platform-reset-gpio')}  esd-err-irq-gpio={u32_list(pnode, 'qcom,mdss-dsi-esd-err-irq-gpio')}")
    print(f"  on-cmd source: {'timing' if 'qcom,mdss-dsi-on-command' in tnode['_props'] else 'panel-root'}")
    print(f"  timings available: {list(timings['_children'].keys())}")
    # Also check DSI lanes / controller count / topology
    for k in ["qcom,mdss-dsi-panel-controller", "qcom,mdss-dsi-lane-0-state", "qcom,mdss-dsi-lane-1-state",
              "qcom,mdss-dsi-lane-2-state", "qcom,mdss-dsi-lane-3-state", "qcom,mdss-dsi-border-color",
              "qcom,mdss-dsi-t-clk-post", "qcom,mdss-dsi-t-clk-pre", "qcom,dsi-ctrl-num", "qcom,mdss-dsi-stream",
              "qcom,mdss-dsi-panel-destination", "qcom,mdss-dsi-bpp"]:
        if k in pnode["_props"]:
            print(f"  pnode.{k}={u32_list(pnode, k)}")
    for k in ["qcom,display-topology", "qcom,mdss-dsc-version", "qcom,mdss-dsc-scr-version", "qcom,compression-mode",
              "qcom,mdss-dsi-h-front-porch", "qcom,mdss-dsi-h-back-porch", "qcom,mdss-dsi-h-pulse-width",
              "qcom,mdss-dsi-v-front-porch", "qcom,mdss-dsi-v-back-porch", "qcom,mdss-dsi-v-pulse-width",
              "qcom,mdss-dsi-panel-framerate", "qcom,mdss-dsi-panel-clockrate"]:
        if k in tnode["_props"]:
            val = tnode["_props"][k]
            if len(val) % 4 == 0 and len(val) <= 32:
                print(f"  timing.{k}={u32_list(tnode, k)}")
            else:
                print(f"  timing.{k}={cstr(tnode, k)}")


def fmt_reg(node: dict):
    vals = u32_list(node, "reg")
    return ", ".join(f"{x:#x}" for x in vals) if vals else "(none)"


def audit_hw(root: dict):
    print("\n=== HARDWARE AUDIT (warsaw vs annibale) ===")
    checks = [
        ("GICv3", "/soc/interrupt-controller@16000000"),
        ("GIC ITS", "/soc/interrupt-controller@16000000/msi-controller@0x16040000"),
        ("PDC", "/soc/interrupt-controller@b220000"),
        ("arch_timer", "/soc/timer"),
        ("IPCC", "/soc/qcom,ipcc@406000"),
        ("TLMM", "/soc/pinctrl@f000000"),
        ("GCC", "/soc/clock-controller@100000"),
        ("DISPCC", "/soc/clock-controller@af00000"),
        ("DISPCC (root)", "/clock-controller@af00000"),
        ("SPMI arb", "/soc/qcom,spmi@c42d000"),
        ("MDP", "/soc/qcom,mdss_mdp@ae00000"),
        ("DSI ctrl0", "/soc/qcom,mdss_dsi_ctrl0@ae94000"),
        ("DSI phy0", "/soc/qcom,mdss_dsi_phy0@ae95500"),
        ("DSI ctrl1", "/soc/qcom,mdss_dsi_ctrl1@ae96000"),
        ("DSI phy1", "/soc/qcom,mdss_dsi_phy1@ae97500"),
        ("SPI touch bus", "/soc/qcom,qupv3_1_geni_se@ac0000/spi@a88000"),
        ("Goodix touch", "/soc/qcom,qupv3_1_geni_se@ac0000/spi@a88000/goodix@0"),
        ("UART SE7", "/soc/qcom,qupv3_1_geni_se@ac0000/qcom,qup_uart@a9c000"),
        ("HSUART SE14", "/soc/qcom,qupv3_2_geni_se@8c0000/qcom,qup_uart@898000"),
        ("I2C SE5 (chg)", "/soc/qcom,qupv3_1_geni_se@ac0000/i2c@a94000"),
        ("I2C hub0 (amp)", "/soc/qcom,qupv3_i2c_geni_se@9c0000/i2c@980000"),
        ("PMIH haptics", "/soc/qcom,spmi@c42d000/qcom,pmih010x@7/qcom,hv-haptics@f000"),
        ("WLAN kiwi", "/soc/qcom,cnss-kiwi@b0000000"),
        ("PCIe RC0", "/soc/pcie@1c00000"),
        ("BT kiwi", "/soc/bt_kiwi"),
        ("apps_smmu", "/soc/apps-smmu@15000000"),
        ("kgsl_smmu", "/soc/qcom,kgsmmu@3da0000"),
        ("UFSHC", "/soc/ufshc@1d84000"),
        ("Modem PAS", "/soc/remoteproc-mss@04080000"),
        ("ADSP PAS", "/soc/remoteproc-adsp@03000000"),
        ("CDSP PAS", "/soc/remoteproc-cdsp@32300000"),
        ("camcc", "/soc/clock-controller@ade0000"),
        ("CCI0", "/soc/qcom,cci0@ac7b000"),
        ("splash_region", "/reserved-memory/splash_region"),
        ("ramoops", "/reserved-memory/ramoops-region"),
        ("aop_cmd_db", "/reserved-memory/aop_cmd_db_region@81c60000"),
        ("smem", "/reserved-memory/smem_region@81d00000"),
        ("mpss_mem", "/reserved-memory/mpss_region@8ba00000"),
        ("cdsp_mem", "/reserved-memory/cdsp_region@9d200000"),
        ("adspslpi_mem", "/reserved-memory/adspslpi_region@9ee00000"),
    ]
    for label, path in checks:
        n = get_node(root, path)
        if n is None:
            print(f"  MISS  {label:18s} {path}")
        else:
            st = cstr(n, "status", "ok(default)")
            comp = cstr(n, "compatible", "")[:48]
            print(f"  OK    {label:18s} status={st:10s} reg={fmt_reg(n)[:42]:42s} compat={comp}")


def main():
    dtb_path = r"g:\IOS\warsaw-port\dtb\warsaw-live.dtb"
    out_xml = r"g:\IOS\warsaw-port\dtb\Panel_xiaomi_p12x_42_02_0a_dsc_cmd.xml"
    with open(dtb_path, "rb") as f:
        data = f.read()
    print(f"Loaded {dtb_path}: {len(data)} bytes")
    root = parse_fdt(data)
    print(f"Root model: {cstr(root, 'model')}")
    print(f"Root compatible: {cstr(root, 'compatible')}")

    # Find p12x panels
    mdp = get_node(root, "/soc/qcom,mdss_mdp@ae00000")
    p12_panels = [k for k in mdp["_children"] if "p12" in k or "dsi_" in k]
    print(f"Panels in MDP: {p12_panels}")

    panel_key = "qcom,mdss_dsi_p12x_42_02_0a_dsc_cmd"
    # timing@1 is 120Hz (checked earlier)
    generate_panel_xml(root, panel_key, "timing@1", out_xml, "Panel_xiaomi_p12x_42_02_0a_dsc_cmd")
    audit_hw(root)


if __name__ == "__main__":
    main()
