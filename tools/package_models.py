"""Which KiCad 3D models are rendered into package pictures (app/static/packages/<folder>/<name>.png).

The key is the picture name, the value is the model path in https://gitlab.com/kicad/libraries/kicad-packages3D
(without ".3dshapes" and ".step"). Which picture goes with which value of the "Package" field:
see app/domain/packages.py."""

_CHIP = {"0201": "0603", "0402": "1005", "0603": "1608", "0805": "2012", "1206": "3216",
         "1210": "3225", "2010": "5025", "2512": "6332"}

MODELS: dict[str, str] = {
    # chips: resistor, capacitor, LED and inductor separately, since they look different
    **{f"r-{s}": f"Resistor_SMD/R_{s}_{m}Metric" for s, m in _CHIP.items()},
    **{f"c-{s}": f"Capacitor_SMD/C_{s}_{m}Metric" for s, m in _CHIP.items()},
    **{f"led-{s}": f"LED_SMD/LED_{s}_{m}Metric" for s, m in _CHIP.items()},
    **{f"l-{s}": f"Inductor_SMD/L_{s}_{m}Metric" for s, m in _CHIP.items()},
    "led-3528": "LED_SMD/LED_1210_3225Metric",  # there is no PLCC-2 3528 in the library: the closest chip by size
    "led-5050": "LED_SMD/LED_RGB_5050-6",
    # capacitors
    "cap-disc": "Capacitor_THT/C_Disc_D5.0mm_W2.5mm_P5.00mm",
    "tant-a": "Capacitor_Tantalum_SMD/CP_EIA-3216-18_Kemet-A",
    "tant-b": "Capacitor_Tantalum_SMD/CP_EIA-3528-21_Kemet-B",
    "tant-c": "Capacitor_Tantalum_SMD/CP_EIA-6032-28_Kemet-C",
    "tant-d": "Capacitor_Tantalum_SMD/CP_EIA-7343-31_Kemet-D",
    "tant-e": "Capacitor_Tantalum_SMD/CP_EIA-7343-43_Kemet-X",
    "tant-tht": "Capacitor_THT/CP_Radial_Tantal_D4.5mm_P2.50mm",
    # transistors, regulators
    "to-92": "Package_TO_SOT_THT/TO-92_Inline",
    "to-126": "Package_TO_SOT_THT/TO-126-3_Vertical",
    "to-220": "Package_TO_SOT_THT/TO-220-3_Vertical",
    "to-220f": "Package_TO_SOT_THT/TO-220F-3_Vertical",
    "to-247": "Package_TO_SOT_THT/TO-247-3_Vertical",
    "to-3p": "Package_TO_SOT_THT/TO-3P-3_Vertical",
    "sot-23": "Package_TO_SOT_SMD/SOT-23",
    "sot-23-5": "Package_TO_SOT_SMD/SOT-23-5",
    "sot-23-6": "Package_TO_SOT_SMD/SOT-23-6",
    "sot-89": "Package_TO_SOT_SMD/SOT-89-3",
    "sot-223": "Package_TO_SOT_SMD/SOT-223",
    "dpak": "Package_TO_SOT_SMD/TO-252-2",
    "d2pak": "Package_TO_SOT_SMD/TO-263-2",
    "pqfn": "Package_SO/Vishay_PowerPAK_SO-8",
    "to-3": "Package_TO_SOT_THT/TO-3",
    "to-18": "Package_TO_SOT_THT/TO-18-3",
    "to-39": "Package_TO_SOT_THT/TO-39-3",
    "to-251": "Package_TO_SOT_THT/TO-251-3_Vertical",
    "to-262": "Package_TO_SOT_THT/TO-262-3_Vertical",
    "to-264": "Package_TO_SOT_THT/TO-264-3_Vertical",
    "to-247-4": "Package_TO_SOT_THT/TO-247-4_Vertical",
    "sot-323": "Package_TO_SOT_SMD/SOT-323_SC-70",
    "sot-363": "Package_TO_SOT_SMD/SOT-363_SC-70-6",
    "sot-523": "Package_TO_SOT_SMD/SOT-323_SC-70",  # there is no SOT-523 in the library: the same shape, only smaller
    # ICs
    **{f"dip-{n}": f"Package_DIP/DIP-{n}_W7.62mm" for n in (8, 14, 16, 18, 20, 28)},
    "dip-40": "Package_DIP/DIP-40_W15.24mm",
    "dip-24": "Package_DIP/DIP-24_W7.62mm",
    "dip-24w": "Package_DIP/DIP-24_W15.24mm",
    "sip-9": "Package_SIP/SIP-9_21.54x3mm_P2.54mm",
    "soic-24w": "Package_SO/SOIC-24W_7.5x15.4mm_P1.27mm",
    "soic-28w": "Package_SO/SOIC-28W_7.5x17.9mm_P1.27mm",
    "esop-8": "Package_SO/SOIC-8-1EP_3.9x4.9mm_P1.27mm_EP2.41x3.81mm",
    "ssop-16": "Package_SO/SSOP-16_5.3x6.2mm_P0.65mm",
    "ssop-20": "Package_SO/SSOP-20_5.3x7.2mm_P0.65mm",
    "ssop-28": "Package_SO/SSOP-28_5.3x10.2mm_P0.65mm",
    "tssop-8": "Package_SO/TSSOP-8_3x3mm_P0.65mm",
    "tssop-14": "Package_SO/TSSOP-14_4.4x5mm_P0.65mm",
    "tssop-16": "Package_SO/TSSOP-16_4.4x5mm_P0.65mm",
    "tssop-20": "Package_SO/TSSOP-20_4.4x6.5mm_P0.65mm",
    "tssop-24": "Package_SO/TSSOP-24_4.4x7.8mm_P0.65mm",
    "tssop-28": "Package_SO/TSSOP-28_4.4x9.7mm_P0.65mm",
    "msop-8": "Package_SO/MSOP-8_3x3mm_P0.65mm",
    "msop-10": "Package_SO/MSOP-10_3x3mm_P0.5mm",
    "sot-353": "Package_TO_SOT_SMD/SOT-353_SC-70-5",
    "sot-23-8": "Package_TO_SOT_SMD/SOT-23-8",
    "dfn-8": "Package_DFN_QFN/DFN-8-1EP_3x3mm_P0.65mm_EP1.55x2.4mm",
    "qfn-16": "Package_DFN_QFN/QFN-16-1EP_3x3mm_P0.5mm_EP1.7x1.7mm",
    "qfn-20": "Package_DFN_QFN/QFN-20-1EP_4x4mm_P0.5mm_EP2.5x2.5mm",
    "qfn-24": "Package_DFN_QFN/QFN-24-1EP_4x4mm_P0.5mm_EP2.6x2.6mm",
    "qfn-28": "Package_DFN_QFN/QFN-28-1EP_5x5mm_P0.5mm_EP3.35x3.35mm",
    "qfn-32": "Package_DFN_QFN/QFN-32-1EP_5x5mm_P0.5mm_EP3.45x3.45mm",
    "qfn-48": "Package_DFN_QFN/QFN-48-1EP_7x7mm_P0.5mm_EP5.15x5.15mm",
    "qfn-56": "Package_DFN_QFN/QFN-56-1EP_8x8mm_P0.5mm_EP4.5x5.2mm",
    "qfn-64": "Package_DFN_QFN/QFN-64-1EP_9x9mm_P0.5mm_EP4.1x4.1mm",
    "lqfp-32": "Package_QFP/LQFP-32_7x7mm_P0.8mm",
    "lqfp-44": "Package_QFP/LQFP-44_10x10mm_P0.8mm",
    "lqfp-48": "Package_QFP/LQFP-48_7x7mm_P0.5mm",
    "lqfp-64": "Package_QFP/LQFP-64_10x10mm_P0.5mm",
    "lqfp-100": "Package_QFP/LQFP-100_14x14mm_P0.5mm",
    "lqfp-144": "Package_QFP/LQFP-144_20x20mm_P0.5mm",
    "tqfp-32": "Package_QFP/TQFP-32_7x7mm_P0.8mm",
    "tqfp-44": "Package_QFP/TQFP-44_10x10mm_P0.8mm",
    "bga": "Package_BGA/BGA-100_9.0x9.0mm_Layout10x10_P0.8mm",
    "to-220-5": "Package_TO_SOT_THT/TO-220-5_Vertical",
    "to-263-5": "Package_TO_SOT_SMD/TO-263-5_TabPin3",
    "soic-8": "Package_SO/SOIC-8_3.9x4.9mm_P1.27mm",
    "soic-14": "Package_SO/SOIC-14_3.9x8.7mm_P1.27mm",
    "soic-16": "Package_SO/SOIC-16_3.9x9.9mm_P1.27mm",
    "soic-20": "Package_SO/SOIC-20W_7.5x12.8mm_P1.27mm",
    "tssop": "Package_SO/TSSOP-16_4.4x5mm_P0.65mm",
    "msop": "Package_SO/MSOP-8_3x3mm_P0.65mm",
    "qfn": "Package_DFN_QFN/QFN-32-1EP_5x5mm_P0.5mm_EP3.45x3.45mm",
    "lqfp": "Package_QFP/LQFP-48_7x7mm_P0.5mm",
    # diodes and bridges
    "do-35": "Diode_THT/D_DO-35_SOD27_P7.62mm_Horizontal",
    "do-41": "Diode_THT/D_DO-41_SOD81_P10.16mm_Horizontal",
    "do-201": "Diode_THT/D_DO-201_P15.24mm_Horizontal",
    "sod-123": "Diode_SMD/D_SOD-123",
    "sod-323": "Diode_SMD/D_SOD-323",
    "minimelf": "Diode_SMD/D_MiniMELF",
    "sma": "Diode_SMD/D_SMA",
    "smb": "Diode_SMD/D_SMB",
    "smc": "Diode_SMD/D_SMC",
    "bridge-dip4": "Diode_THT/Diode_Bridge_DIP-4_W7.62mm_P5.08mm",
    "bridge-mb": "Diode_SMD/Diode_Bridge_Diotec_ABS",
    "bridge-kbp": "Diode_THT/Diode_Bridge_Vishay_KBL",  # the same flat shape with 4 leads in a row
    "bridge-kbu": "Diode_THT/Diode_Bridge_Vishay_KBU",
    "bridge-gbu": "Diode_THT/Diode_Bridge_Vishay_GBU",
    "bridge-kbpc": "Diode_THT/Diode_Bridge_28.6x28.6x7.3mm_P18.0mm_P11.6mm",
    # crystals
    "hc49u": "Crystal/Crystal_HC49-U_Vertical",
    "hc49s": "Crystal/Crystal_HC49-4H_Vertical",
    "xtal-3215": "Crystal/Crystal_SMD_MicroCrystal_CC7V-T1A-2Pin_3.2x1.5mm",
    "xtal-3225": "Crystal/Crystal_SMD_3225-4Pin_3.2x2.5mm",
    "xtal-5032": "Crystal/Crystal_SMD_0603-2Pin_6.0x3.5mm",  # there is no 5.0×3.2 in the library: the closest 2-pin one
    "xtal-7050": "Oscillator/Oscillator_SMD_Abracon_ASV-4Pin_7.0x5.1mm",
    "osc-dip": "Oscillator/Oscillator_DIP-14",
    # optocouplers
    "dip-4": "Package_DIP/DIP-4_W7.62mm",
    "dip-6": "Package_DIP/DIP-6_W7.62mm",
    "smdip-4": "Package_DIP/SMDIP-4_W9.53mm",
    "smdip-6": "Package_DIP/SMDIP-6_W9.53mm",
    "sop-4": "Package_SO/SOP-4_4.4x2.6mm_P1.27mm",
    "sop-6": "Package_SO/SO-6_4.4x3.6mm_P1.27mm",
    # more ICs
    "soic-16w": "Package_SO/SOIC-16W_7.5x10.3mm_P1.27mm",
    "soic-18w": "Package_SO/SOIC-18W_7.5x11.6mm_P1.27mm",
    "tsot-23-5": "Package_TO_SOT_SMD/TSOT-23-5",
    "tsot-23-6": "Package_TO_SOT_SMD/TSOT-23-6",
    "qfn-40": "Package_DFN_QFN/QFN-40-1EP_6x6mm_P0.5mm_EP4.6x4.6mm",
    "tqfp-48": "Package_QFP/TQFP-48_7x7mm_P0.5mm",
    "tqfp-64": "Package_QFP/TQFP-64_10x10mm_P0.5mm",
    "tqfp-100": "Package_QFP/TQFP-100_14x14mm_P0.5mm",
    # SMD inductors
    "l-cd": "Inductor_SMD/L_Bourns_SDR1806",  # an open coil like CD32/CD43/CD54 (there are no Sumida CD models)
    "l-4018": "Inductor_SMD/L_Bourns-SRN4018",
    "l-6045": "Inductor_SMD/L_TDK_SLF6045",
    "l-1260": "Inductor_SMD/L_Bourns_SRR1260",
    # crystals
    "xtal-2520": "Crystal/Crystal_SMD_2520-4Pin_2.5x2.0mm",
    "xtal-2016": "Crystal/Crystal_SMD_2016-4Pin_2.0x1.6mm",
    "xtal-2x6": "Crystal/Crystal_C26-LF_D2.1mm_L6.5mm_Horizontal",
    "xtal-3x8": "Crystal/Crystal_C38-LF_D3.0mm_L8.0mm_Horizontal",
}


# which folder a picture goes to (by the start of its name); the site looks in all folders, so names must be unique
FOLDERS = [
    ("resistors", ("r-",)),
    ("capacitors", ("c-", "cap-", "tant-")),
    ("inductors", ("l-",)),
    ("leds", ("led-",)),
    ("diodes", ("do-", "sod-", "minimelf", "sma", "smb", "smc")),
    ("bridges", ("bridge-",)),
    ("crystals", ("xtal-", "hc49", "osc-")),
    ("ics", ("dip-", "sip-", "soic-", "esop-", "ssop-", "tssop", "msop", "sop-", "smdip-", "dfn-", "qfn", "lqfp",
             "tqfp-", "plcc-", "bga", "tsot-", "sot-23-", "sot-353", "to-220-5", "to-263-5")),
    ("transistors", ("kt-", "tumt", "psop", "atv", "to-", "sot-", "dpak", "d2pak", "pqfn")),
]


def folder(name: str) -> str:
    return next(f for f, starts in FOLDERS if name.startswith(starts))

