"""Starter category tree and fields. Created only on the first start, in the language set by
ECM_LANG (English by default; names are translated with the same catalogs as the interface).
After that everything is edited in the interface (Settings → Categories) and is plain data.

Parent categories here are just folders without fields. Every subcategory has its own set of
fields, because, e.g., op-amps and logic have nothing in common."""
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from . import i18n
from .models import AttributeDef, Category, Location, Part, Setting, StockMovement
from .units import LEGACY_UNITS

N, T, C, B = "number", "text", "choice", "bool"


def a(key, name, kind=T, unit="", choices="", in_list=True):
    return (key, name, kind, unit, choices, in_list)


def cat(name, slug, icon="", attrs=(), children=()):
    return {"name": name, "slug": slug, "icon": icon, "attrs": list(attrs), "children": list(children)}


# ---- typical package lists ----
SMD_CHIP = "0201\n0402\n0603\n0805\n1206\n1210\n2010\n2512"
TR_PKG = ("TO-92\nTO-92S\nTO-18\nTO-39\nTO-126\nTO-220\nTO-220F\nIPAK (TO-251)\nI2PAK (TO-262)\nTO-247\nTO-247-4\nTO-3P\nTO-264\nTO-3\nSOT-23\nSOT-323 (SC-70)\nSOT-523\n"
          "SOT-416 (SC-75)\nSOT-723\nSOT-553\nSOT-563\nSOT-346 (SC-59)\nSOT-457 (SC-74)\n"
          "SOT-23-5\nSOT-23-6\nSOT-363 (SC-88)\nSOT-89\nSOT-223\nDPAK (TO-252)\nD2PAK (TO-263)\nSO-8\nDFN/PowerPAK\n"
          "TO-5\nTO-8\nTO-36\nTO-46\nTO-52\nTO-66\nTO-72\nTO-202\nTO-218\nTO-226\nTO-254\nTO-257\nTO-258\nTO-259\nTO-267\nKT-13\nTUMT3\nTUMT5\nTUMT6\nPSOP8S\nATV")
IC_PKG = "DIP-8\nDIP-14\nDIP-16\nDIP-18\nDIP-20\nDIP-24\nDIP-24W\nDIP-28\nDIP-40\nSIP-9\nSOIC-8\nESOP-8\nSOIC-14\nSOIC-16\nSOIC-20\nSOIC-16W\nSOIC-18W\nSOIC-24W\nSOIC-28W\nSSOP-16\nSSOP-20\nSSOP-28\nTSSOP-8\nTSSOP-14\nTSSOP-16\nTSSOP-20\nTSSOP-24\nTSSOP-28\nMSOP-8\nMSOP-10\nSOT-23-5\nSOT-23-6\nSOT-23-8\nTSOT-23-5\nTSOT-23-6\nSOT-353 (SC-70-5)\nSOT-363 (SC-88)\nDFN-8\nQFN-16\nQFN-20\nQFN-24\nQFN-28\nQFN-32\nQFN-40\nQFN-48\nQFN-56\nQFN-64\nLQFP-32\nLQFP-44\nLQFP-48\nLQFP-64\nLQFP-100\nLQFP-144\nTQFP-32\nTQFP-44\nTQFP-48\nTQFP-64\nTQFP-100\nPLCC-28\nPLCC-44\nBGA\nTO-92\nTO-220\nTO-220-5\nTO-263-5\nModule"
REG_PKG = "TO-92\nTO-220\nTO-220-5\nTO-263\nTO-263-5\nSOT-23\nSOT-23-5\nTSOT-23-5\nTSOT-23-6\nSOT-89\nSOT-223\nDPAK (TO-252)\nSOIC-8\nESOP-8\nMSOP-8\nDFN-8\nModule"
DIODE_PKG = "DO-35\nDO-41\nDO-201\nSOD-123\nSOD-323\nSOD-80 (MiniMELF)\nSMA\nSMB\nSMC\nTO-220\nSOT-23"
OPTO_PKG = "DIP-4\nDIP-4 SMD\nSOP-4\nDIP-6\nDIP-6 SMD\nSOP-6\nDIP-8\nSOIC-8\nDIP-16"
L_PKG = "0402\n0603\n0805\n1206\n1210\nCD32\nCD43\nCD54\n4018\n6045\n1260 (12×12)"
XTAL_PKG = "HC-49/U\nHC-49/S\nCylinder 2×6\nCylinder 3×8\n2016\n2520\n3215\n3225\n5032\n7050\nDIP-8/14"

PKG = lambda choices=IC_PKG: a("package", "Package", C, "", choices)  # noqa: E731

TREE = [
    cat("Resistors", "resistors", "🟫", children=[
        cat("Through-hole (THT)", "resistors-tht", attrs=[
            a("resistance", "Resistance", N, "Ω"), a("tolerance", "Tolerance", N, "%"),
            a("power", "Power", N, "W"),
            a("type", "Type", C, "", "Metal film\nCarbon\nMetal oxide"),
        ]),
        cat("SMD", "resistors-smd", attrs=[
            a("resistance", "Resistance", N, "Ω"), a("package", "Case size", C, "", SMD_CHIP),
            a("tolerance", "Tolerance", N, "%"), a("power", "Power", N, "W", in_list=False),
        ]),
        cat("Power (cement, wirewound)", "resistors-power", attrs=[
            a("resistance", "Resistance", N, "Ω"), a("power", "Power", N, "W"),
            a("type", "Type", C, "", "Cement\nWirewound\nAluminium housed\nShunt"),
            a("tolerance", "Tolerance", N, "%", in_list=False),
        ]),
        cat("Resistor arrays", "resistor-arrays", attrs=[
            a("resistance", "Resistance", N, "Ω"), a("elements", "Number of resistors", N),
            a("circuit", "Circuit", C, "", "Common pin (SIP)\nIndependent\nSMD array"),
            a("package", "Package"),
        ]),
    ]),
    cat("Potentiometers", "potentiometers", "🎚️", children=[
        cat("Variable resistors", "pots", attrs=[
            a("resistance", "Resistance", N, "Ω"),
            a("taper", "Taper", C, "", "Linear (B)\nLogarithmic (A)\nReverse logarithmic (C)"),
            a("gangs", "Gangs", N), a("shaft", "Shaft", T, in_list=False),
        ]),
        cat("Trimmers", "trimmers", attrs=[
            a("resistance", "Resistance", N, "Ω"),
            a("type", "Type", C, "", "Single-turn\nMulti-turn (3296)\nSMD"),
        ]),
        cat("Encoders", "encoders", attrs=[
            a("pulses", "Pulses per revolution", N), a("button", "Push button", B),
            a("type", "Type", C, "", "Mechanical\nOptical\nMagnetic"),
        ]),
    ]),
    cat("Capacitors", "capacitors", "🔋", children=[
        cat("Ceramic", "caps-ceramic", attrs=[
            a("capacitance", "Capacitance", N, "F"), a("voltage", "Voltage", N, "V"),
            a("dielectric", "Dielectric", C, "", "C0G/NP0\nX7R\nX5R\nY5V\nZ5U"),
            a("package", "Package", C, "", "THT\n" + SMD_CHIP),
            a("tolerance", "Tolerance", N, "%", in_list=False),
        ]),
        cat("Electrolytic", "caps-electrolytic", attrs=[
            a("capacitance", "Capacitance", N, "F"), a("voltage", "Voltage", N, "V"),
            a("temp", "Max. temperature", C, "", "85 °C\n105 °C\n125 °C"),
            a("low_esr", "Low ESR", B), a("size", "Size (D×H)", T),
            a("mount", "Mounting", C, "", "Through-hole\nSMD"),
        ]),
        cat("Tantalum", "caps-tantalum", attrs=[
            a("capacitance", "Capacitance", N, "F"), a("voltage", "Voltage", N, "V"),
            a("package", "Package", C, "", "A (3216)\nB (3528)\nC (6032)\nD (7343)\nE (7343-43)\nThrough-hole"),
        ]),
        cat("Film", "caps-film", attrs=[
            a("capacitance", "Capacitance", N, "F"), a("voltage", "Voltage", N, "V"),
            a("type", "Type", C, "", "Polypropylene (MKP)\nPolyester (MKT)\nX2 (mains)\nY2 (mains)"),
            a("pitch", "Lead pitch", N, "mm"),
        ]),
        cat("Supercapacitors", "supercaps", attrs=[
            a("capacitance", "Capacitance", N, "F"), a("voltage", "Voltage", N, "V"), a("size", "Size", T),
        ]),
    ]),
    cat("Inductors", "inductors", "🌀", children=[
        cat("Through-hole inductors", "inductors-tht", attrs=[
            a("inductance", "Inductance", N, "H"), a("current", "Current", N, "A"),
            a("type", "Type", C, "", "Axial\nRadial\nToroidal\nCommon mode"),
            a("dcr", "Winding resistance", N, "Ω", in_list=False),
        ]),
        cat("SMD inductors", "inductors-smd", attrs=[
            a("inductance", "Inductance", N, "H"), a("current", "Current", N, "A"),
            a("package", "Package", C, "", L_PKG), a("shielded", "Shielded", B),
            a("dcr", "Winding resistance", N, "Ω", in_list=False),
        ]),
        cat("Transformers", "transformers", attrs=[
            a("type", "Type", C, "", "Mains\nSwitch-mode\nSignal\nCurrent sensing"),
            a("power", "Power", N, "W"), a("voltages", "Winding voltages", T),
        ]),
    ]),
    cat("Diodes", "diodes", "➡️", children=[
        cat("Rectifier", "diodes-rectifier", attrs=[
            a("vrrm", "Reverse voltage", N, "V"), a("current", "Forward current", N, "A"),
            a("fast", "Fast recovery", B), PKG(DIODE_PKG),
        ]),
        cat("Schottky", "diodes-schottky", attrs=[
            a("vrrm", "Reverse voltage", N, "V"), a("current", "Forward current", N, "A"),
            a("vf", "Forward voltage drop", N, "V", in_list=False), PKG(DIODE_PKG),
        ]),
        cat("Zener", "zeners", attrs=[
            a("vz", "Zener voltage", N, "V"), a("power", "Power", N, "W"), PKG(DIODE_PKG),
        ]),
        cat("TVS diodes", "tvs", attrs=[
            a("vrwm", "Working voltage", N, "V"), a("power", "Peak pulse power", N, "W"),
            a("bidirectional", "Bidirectional", B), PKG(DIODE_PKG),
        ]),
        cat("Switching / signal", "diodes-signal", attrs=[
            a("vrrm", "Reverse voltage", N, "V"), a("current", "Forward current", N, "A"), PKG(DIODE_PKG),
        ]),
        cat("Bridge rectifiers", "bridges", attrs=[
            a("vrrm", "Voltage", N, "V"), a("current", "Current", N, "A"),
            a("package", "Package", C, "", "DB (DIP-4)\nMB (SMD)\nKBP\nKBU\nGBU\nKBPC (square)"),
        ]),
    ]),
    cat("LEDs", "leds", "💡", children=[
        cat("Through-hole LEDs", "leds-tht", attrs=[
            a("color", "Color", C, "", "Red\nGreen\nBlue\nYellow\nWhite\nWarm white\nOrange\nBicolor\nRGB\nIR\nUV"),
            a("size", "Size", C, "", "3 mm\n5 mm\n8 mm\n10 mm\nRectangular"),
            a("lens", "Lens", C, "", "Clear\nDiffused\nTinted", in_list=False),
            a("vf", "Forward voltage", N, "V", in_list=False), a("current", "Current", N, "A", in_list=False),
        ]),
        cat("SMD", "leds-smd", attrs=[
            a("color", "Color", C, "", "Red\nGreen\nBlue\nYellow\nWhite\nWarm white\nOrange\nRGB\nIR\nUV"),
            a("package", "Package", C, "", "0402\n0603\n0805\n1206\n3528\n5050\n5730\n3030"),
            a("vf", "Forward voltage", N, "V", in_list=False),
        ]),
        cat("Addressable (WS2812 etc.)", "leds-addressable", attrs=[
            a("chip", "Controller", C, "", "WS2812B\nWS2811\nSK6812\nAPA102\nWS2813"),
            a("form", "Form", C, "", "Single LEDs\nStrip\nMatrix\nRing\nModule"),
            a("count", "Number of LEDs", N), a("voltage", "Supply", N, "V"),
        ]),
        cat("LED displays and matrices", "led-displays", attrs=[
            a("type", "Type", C, "", "7-segment\n8×8 matrix\nBar graph\nCharacter"),
            a("digits", "Digits", N), a("common", "Common", C, "", "Anode\nCathode"),
            a("color", "Color", T),
        ]),
    ]),
    cat("Transistors", "transistors", "🔺", children=[
        cat("Bipolar", "bjt", attrs=[
            a("polarity", "Structure", C, "", "NPN\nPNP\nDarlington NPN\nDarlington PNP"),
            a("vceo", "Vce max", N, "V"), a("ic", "Ic max", N, "A"),
            a("power", "Power", N, "W", in_list=False), a("hfe", "hFE", T, in_list=False),
            a("ft", "Transition frequency", N, "Hz", in_list=False),
            PKG(TR_PKG), a("pinout", "Pinout", T, in_list=False),
        ]),
        cat("MOSFET", "mosfet", attrs=[
            a("channel", "Channel", C, "", "N\nP\nN+P (pair)"),
            a("vds", "Vds max", N, "V"), a("id_max", "Id max", N, "A"), a("rds_on", "Rds(on)", N, "Ω"),
            a("vgs_th", "Vgs(th), V", T, in_list=False), a("logic_level", "Logic level", B, in_list=False),
            PKG(TR_PKG), a("pinout", "Pinout", T, in_list=False),
        ]),
        cat("IGBT", "igbt", attrs=[
            a("vce", "Vce max", N, "V"), a("ic", "Ic max", N, "A"),
            a("diode", "Built-in diode", B), PKG(TR_PKG),
        ]),
        cat("JFET", "jfet", attrs=[
            a("channel", "Channel", C, "", "N\nP"), a("vds", "Vds max", N, "V"),
            a("idss", "Idss", N, "A"), PKG(TR_PKG),
        ]),
    ]),
    cat("ICs", "ics", "🔲", children=[
        cat("Op-amps", "opamps", attrs=[
            a("channels", "Channels", N), a("vs_min", "Min. supply", N, "V"), a("vs_max", "Max. supply", N, "V"),
            a("gbw", "Bandwidth (GBW)", N, "Hz"), a("rail_to_rail", "Rail-to-rail", B), PKG(),
        ]),
        cat("Comparators", "comparators", attrs=[
            a("channels", "Channels", N), a("vs_max", "Max. supply", N, "V"),
            a("output", "Output", C, "", "Open collector\nPush-pull"), PKG(),
        ]),
        cat("Timers", "timer-ics", attrs=[
            a("channels", "Channels", N), a("tech", "Technology", C, "", "Bipolar (NE555)\nCMOS (7555)"),
            a("vs_max", "Max. supply", N, "V"), PKG(),
        ]),
        cat("Logic", "logic", attrs=[
            a("series", "Series", C, "", "74HC\n74HCT\n74LS\n74LVC\n74AHC\nCD4000\nК155/К555"),
            a("function", "Function", C, "", "NAND\nNOR\nAND\nOR\nNOT (inverter)\nXOR\nFlip-flop\nCounter\nShift register\nDecoder\nMultiplexer\nBuffer"),
            a("vcc", "Supply", T), PKG(),
        ]),
        cat("Drivers", "drivers", attrs=[
            a("load", "Load", C, "", "Motor\nStepper motor\nMOSFET gate\nLEDs\nRelay\nDisplay"),
            a("current", "Output current", N, "A"), a("voltage", "Load voltage", N, "V"), PKG(),
        ]),
        cat("Real-time clocks (RTC)", "rtc", attrs=[
            a("interface", "Interface", C, "", "I2C\nSPI"), a("battery", "Battery backup", B),
            a("tcxo", "Temperature compensated", B), PKG(),
        ]),
        cat("Memory", "memory", attrs=[
            a("type", "Type", C, "", "EEPROM\nFlash\nSRAM\nFRAM"), a("size", "Capacity", T),
            a("interface", "Interface", C, "", "I2C\nSPI\nParallel"), PKG(),
        ]),
        cat("ADC / DAC", "adc-dac", attrs=[
            a("type", "Type", C, "", "ADC\nDAC"), a("bits", "Resolution", N), a("channels", "Channels", N),
            a("interface", "Interface", C, "", "I2C\nSPI\nParallel"), PKG(),
        ]),
        cat("Interface ICs", "interface-ics", attrs=[
            a("function", "Purpose", C, "", "USB-UART\nRS-485\nRS-232\nCAN\nPort expander\nLevel shifter\nEthernet"),
            a("vcc", "Supply", T), PKG(),
        ]),
        cat("Optocouplers", "optocouplers", attrs=[
            a("output", "Output", C, "", "Transistor\nDarlington\nTriac\nLogic output\nMOSFET"),
            a("channels", "Channels", N), PKG(OPTO_PKG),
        ]),
        cat("Audio", "audio-ics", attrs=[
            a("function", "Purpose", C, "", "Power amplifier\nPreamplifier\nCodec\nDAC"),
            a("power", "Power", N, "W"), a("vcc", "Supply", T), PKG(),
        ]),
        cat("Other ICs", "ics-other", attrs=[
            a("function", "Purpose", T), a("vcc", "Supply", T), PKG(),
        ]),
    ]),
    cat("Microcontrollers", "mcu", "🧠", children=[
        cat("AVR", "avr"), cat("STM32", "stm32"), cat("ESP", "esp"), cat("PIC", "pic"),
        cat("RP2040 / RP2350", "rp2040"), cat("Other MCUs", "mcu-other"),
    ], attrs=[]),
    cat("Power supply", "power", "⚡", children=[
        cat("Linear regulators", "linear-regs", attrs=[
            a("vout", "Output voltage", T), a("iout", "Current", N, "A"),
            a("polarity", "Polarity", C, "", "Positive\nNegative"),
            a("adjustable", "Adjustable", B), PKG(REG_PKG),
        ]),
        cat("LDO", "ldo", attrs=[
            a("vout", "Output voltage", T), a("iout", "Current", N, "A"),
            a("dropout", "Dropout voltage", N, "V", in_list=False), PKG(REG_PKG),
        ]),
        cat("DC-DC", "dc-dc", attrs=[
            a("topology", "Type", C, "", "Step-down (buck)\nStep-up (boost)\nBuck-boost\nInverting\nIsolated"),
            a("vin_max", "Max. input", N, "V"), a("iout", "Current", N, "A"),
            a("form", "Form", C, "", "Chip\nReady-made module"), PKG(REG_PKG),
        ]),
        cat("Voltage references", "vrefs", attrs=[
            a("vref", "Voltage", T), a("accuracy", "Accuracy", N, "%"), PKG(REG_PKG),
        ]),
        cat("Battery chargers", "chargers", attrs=[
            a("chemistry", "Battery type", C, "", "Li-ion/Li-Po\nLiFePO4\nNiMH\nLead-acid"),
            a("current", "Charge current", N, "A"), a("form", "Form", C, "", "Chip\nReady-made module"),
        ]),
    ]),
    cat("Crystals and resonators", "crystals", "⏱️", attrs=[
        a("frequency", "Frequency", N, "Hz"),
        a("type", "Type", C, "", "Quartz crystal\nCeramic resonator\nOscillator"),
        a("package", "Package", C, "", XTAL_PKG),
        a("load_cap", "Load capacitance", N, "F", in_list=False),
    ]),
    cat("Connectors", "connectors", "🔌", attrs=[
        a("type", "Type", C, "", "Pin headers (PLS)\nFemale headers (PBS)\nJST-XH\nJST-PH\nDupont\nTerminal block\nUSB\nDC\nAudio 3.5\nIDC\nXT60\nDIP socket"),
        a("pins", "Number of pins", N), a("pitch", "Pitch", N, "mm"),
        a("gender", "Gender", C, "", "Male\nFemale\nPair", in_list=False),
    ]),
    cat("Buttons and switches", "switches", "🔘", attrs=[
        a("type", "Type", C, "", "Tactile button\nLatching button\nToggle switch\nDIP switch\nRocker switch\nLimit switch\nRotary switch"),
        a("size", "Size", T), a("current", "Current", N, "A", in_list=False),
    ]),
    cat("Relays", "relays", "🔁", attrs=[
        a("coil_voltage", "Coil voltage", N, "V"), a("contact_current", "Contact current", N, "A"),
        a("contacts", "Contacts", C, "", "1A (NO)\n1B (NC)\n1C (CO)\n2C\nSolid state"),
    ]),
    cat("Fuses", "fuses", "🧯", attrs=[
        a("current", "Current", N, "A"),
        a("type", "Type", C, "", "Glass 5x20\nGlass 6x30\nAutomotive\nResettable (PTC)\nSMD"),
        a("speed", "Speed", C, "", "Fast (F)\nSlow (T)", in_list=False),
        a("voltage", "Voltage", N, "V", in_list=False),
    ]),
    cat("Sensors", "sensors", "🌡️", attrs=[
        a("measures", "Measures", T),
        a("interface", "Interface", C, "", "Analog\nI2C\nSPI\nUART\n1-Wire\nDigital output"),
        a("supply", "Supply", T, in_list=False),
    ]),
    cat("Modules", "modules", "🧩", attrs=[
        a("function", "Purpose", T), a("interface", "Interface", T),
        a("supply", "Supply", T, in_list=False),
    ]),
    cat("Displays", "displays", "🖥️", attrs=[
        a("type", "Type", C, "", "Character LCD\nTFT\nOLED\nE-paper"),
        a("size", "Size / resolution", T),
        a("interface", "Interface", C, "", "I2C\nSPI\nParallel\nUART"),
    ]),
    cat("Other", "other", "📦"),
]

MCU_ATTRS = [
    a("family", "Model / family", T), a("flash", "Flash", T),
    a("form", "Form", C, "", "Chip\nDevelopment board"), PKG(),
]

STORAGE = ("Storage", "Main storage place")  # the first location


# ---------- translation ----------

# abbreviations that other languages write differently (IR, ADC, NAND have Ukrainian forms)
TRANSLATED_ABBREVIATIONS = {"IR", "UV", "NAND", "NOR", "AND", "OR", "XOR", "ADC", "DAC"}


def _translatable(value: str) -> bool:
    """A choice value is translated if it has words ('Module', '3 mm'), not if it is a code ('TO-92', 'NPN')."""
    return any(ch.islower() for ch in value) or value in TRANSLATED_ABBREVIATIONS


def tr(text: str, lang: str) -> str:
    return i18n.gettext(text, lang)


def tr_choices(choices: str, lang: str) -> str:
    return "\n".join(tr(c, lang) if _translatable(c) else c for c in choices.split("\n")) if choices else choices


def translatable_strings() -> list[str]:
    """Every starter string that the catalogs must translate (used by app.i18n.extract)."""
    out: list[str] = list(STORAGE)

    def attrs(items):
        for _key, name, _kind, _unit, choices, _in_list in items:
            out.append(name)
            out.extend(c for c in (choices or "").split("\n") if c and _translatable(c))

    def walk(node):
        out.append(node["name"])
        attrs(node["attrs"])
        for child in node["children"]:
            walk(child)

    for node in TREE:
        walk(node)
    attrs(MCU_ATTRS)
    return list(dict.fromkeys(out))


# ---------- upgrades of databases made by older versions ----------
# Older versions were Ukrainian-only, so these lists are Ukrainian data, kept as it was stored.
# A list is upgraded only if nobody changed it by hand.

def choice_upgrades() -> dict[str, str]:
    """Old standard list (as stored) -> the current one (in Ukrainian)."""
    ic, reg, tr_pkg, xtal = (tr_choices(x, "uk") for x in (IC_PKG, REG_PKG, TR_PKG, XTAL_PKG))
    return {
        "DIP-8\nDIP-14\nDIP-16\nDIP-18\nDIP-20\nDIP-24\nDIP-24W\nDIP-28\nDIP-40\nSIP-9\nSOIC-8\nESOP-8\nSOIC-14\nSOIC-16\nSOIC-20\nSOIC-24W\nSOIC-28W\nSSOP-16\nSSOP-20\nSSOP-28\nTSSOP-8\nTSSOP-14\nTSSOP-16\nTSSOP-20\nTSSOP-24\nTSSOP-28\nMSOP-8\nMSOP-10\nSOT-23-5\nSOT-23-6\nSOT-23-8\nSOT-353 (SC-70-5)\nSOT-363 (SC-88)\nDFN-8\nQFN-16\nQFN-20\nQFN-24\nQFN-28\nQFN-32\nQFN-48\nQFN-56\nQFN-64\nLQFP-32\nLQFP-44\nLQFP-48\nLQFP-64\nLQFP-100\nLQFP-144\nTQFP-32\nTQFP-44\nPLCC-28\nPLCC-44\nBGA\nTO-92\nTO-220\nTO-220-5\nTO-263-5\nМодуль": ic,
        "TO-92\nTO-220\nTO-220-5\nTO-263\nTO-263-5\nSOT-23\nSOT-23-5\nSOT-89\nSOT-223\nDPAK (TO-252)\nSOIC-8\nESOP-8\nMSOP-8\nDFN-8\nМодуль": reg,
        "HC-49/U\nHC-49/S\n3215\n3225\n5032\n7050\nDIP-8/14": xtal,
        "HC-49/U\nHC-49/S\nЦиліндр 2×6\nЦиліндр 3×8\n3215\n3225\n5032\n7050\nDIP-8/14": xtal,
        "DIP-8\nDIP-14\nDIP-16\nDIP-18\nDIP-20\nDIP-28\nDIP-40\nSOIC-8\nSOIC-14\nSOIC-16\nSOIC-20\nTSSOP\nMSOP\nSOT-23-5\nSOT-23-6\nQFN\nQFP/LQFP\nTO-92\nTO-220\nМодуль": ic,
        "TO-92\nTO-220\nTO-263\nSOT-23\nSOT-23-5\nSOT-89\nSOT-223\nDPAK (TO-252)\nSOIC-8\nМодуль": reg,
        "TO-92\nTO-126\nTO-220\nTO-220F\nTO-247\nTO-3P\nSOT-23\nSOT-89\nSOT-223\nDPAK (TO-252)\nD2PAK (TO-263)\nSO-8\nDFN/PowerPAK": tr_pkg,
        "TO-92\nTO-18\nTO-39\nTO-126\nTO-220\nTO-220F\nIPAK (TO-251)\nI2PAK (TO-262)\nTO-247\nTO-247-4\nTO-3P\nTO-264\nTO-3\nSOT-23\nSOT-323 (SC-70)\nSOT-523\nSOT-23-5\nSOT-23-6\nSOT-363 (SC-88)\nSOT-89\nSOT-223\nDPAK (TO-252)\nD2PAK (TO-263)\nSO-8\nDFN/PowerPAK": tr_pkg,  # without TO-92S and the rare ones
    }


def slot_upgrades() -> dict[tuple[str, str], tuple[str, set]]:
    """A field of a certain category gets its own list (instead of the generic or an empty one)."""
    upgrades = choice_upgrades()
    generic_ic = {IC_PKG, tr_choices(IC_PKG, "uk"), *(k for k, v in upgrades.items() if v == tr_choices(IC_PKG, "uk"))}
    return {
        ("optocouplers", "package"): (OPTO_PKG, generic_ic),
        ("inductors-smd", "package"): (L_PKG, {"", None}),
    }


# stock movement notes written by older versions -> the English ones that are now stored and translated on display
LEGACY_NOTES = {"Створено": "Created", "Створено через API": "Created via API", "Редагування": "Edited"}


def _add(db: Session, node: dict, parent: Category | None, sort: int, lang: str):
    c = Category(name=tr(node["name"], lang), slug=node["slug"], icon=node["icon"], sort=sort, parent=parent)
    attrs = node["attrs"] or (MCU_ATTRS if parent is not None and parent.slug == "mcu" else [])
    for i, (key, aname, kind, unit, choices, in_list) in enumerate(attrs):
        c.attributes.append(AttributeDef(
            key=key, name=tr(aname, lang), kind=kind, unit=unit, choices=tr_choices(choices, lang),
            in_list=in_list, sort=i * 10))
    db.add(c)
    for j, child in enumerate(node["children"]):
        _add(db, child, c, j * 10, lang)


SEARCH_FORMAT = "2"  # how values are written in the search text ("11.0592 MHz" in full): a new number rebuilds it


def _upgrade(db: Session) -> None:
    """Bring a database made by an older version up to date."""
    for (slug, key), (new, old) in slot_upgrades().items():
        for adef in db.scalars(select(AttributeDef).where(AttributeDef.key == key)):
            if adef.category.slug == slug and adef.choices in old:
                adef.kind, adef.choices = C, new
    upgrades = choice_upgrades()
    for adef in db.scalars(select(AttributeDef).where(AttributeDef.choices != "")):
        # a category saved in the form has its list with \r\n
        adef.choices = upgrades.get("\n".join(adef.choice_list), adef.choices)
    units_changed = False
    for adef in db.scalars(select(AttributeDef).where(AttributeDef.unit.in_(list(LEGACY_UNITS)))):
        if adef.unit != LEGACY_UNITS[adef.unit]:
            adef.unit = LEGACY_UNITS[adef.unit]
            units_changed = True
    for old, new in LEGACY_NOTES.items():
        db.execute(update(StockMovement).where(StockMovement.note == old).values(note=new))
    db.commit()
    if not (made := db.get(Setting, "search_format")) or made.value != SEARCH_FORMAT:
        units_changed = True
        db.merge(Setting(key="search_format", value=SEARCH_FORMAT))
    known = db.get(Setting, "search_languages")
    langs = " ".join(sorted(i18n.LANGUAGES))
    if known is None or known.value != langs:  # "used" is found by its word in every language: new languages, new words
        from .domain.search.document import reindex_parts
        reindex_parts(db, Part.condition != "")
        db.merge(Setting(key="search_languages", value=langs))
        db.commit()
    if units_changed:  # search text holds formatted values: rebuild it with the new unit symbols
        from .domain.search.document import reindex_parts
        reindex_parts(db)


def seed(db: Session, lang: str | None = None) -> None:
    lang = lang or i18n.DEFAULT
    if db.scalar(select(Category.id).limit(1)) is None:
        for i, node in enumerate(TREE):
            _add(db, node, None, i * 10, lang)
    if db.scalar(select(Location.id).limit(1)) is None:
        db.add(Location(name=tr(STORAGE[0], lang), description=tr(STORAGE[1], lang)))
    db.commit()
    _upgrade(db)
