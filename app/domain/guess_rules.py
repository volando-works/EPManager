"""Dictionary for guessing the category: common markings and words (English, Spanish, Ukrainian and Russian).

CODES: regular expressions for markings (matched at a word start, case-insensitive):
  "AMS1117" → LDO, "IRF540" → MOSFET. The strongest hint.
WORDS: words that may be missing from the category name: "cap", "elko", "n-channel", and the Spanish,
  Ukrainian and Russian words for the same things.
  Compared with the start of a word (4+ letters), short ones exactly. A key may be a whole section
  ("capacitors"): then the word fits all its subcategories, and units, the package or where you
  have more parts pick the exact one.
PACKAGES: the package hints "SMD or through-hole": "0805" → SMD variants, "TO-92" → through-hole.

The key is a category slug. If there is no such category in the database (renamed or deleted),
the rule simply does nothing. Feel free to extend: the order does not matter."""

CODES: dict[str, list[str]] = {
    # diodes
    "diodes-signal": [r"1n4148", r"1n914", r"ll4148", r"bav\d", r"bas\d", r"1ss\d"],
    "diodes-rectifier": [r"1n400\d", r"1n540\d", r"fr10\d", r"fr20\d", r"uf400\d", r"her10\d", r"rl20\d", r"m7\b", r"s1[a-m]\b"],
    "diodes-schottky": [r"1n58\d\d", r"ss[1-5]\d", r"sb\d{3}", r"bat\d", r"sr\d{3}", r"mbr\d", r"sk\d{2,3}[a-z]?\b"],
    "zeners": [r"1n47\d\d", r"1n52\d\d", r"bzx\d", r"bzv\d", r"zmm\d", r"zpd\d", r"\d+v\d?\s*zener"],
    "tvs": [r"p6ke", r"p4ke", r"1\.5ke", r"smbj", r"smaj", r"smcj", r"tvs"],
    "bridges": [r"kbpc\d", r"kbp\d", r"kbl\d", r"kbu\d", r"gbu\d", r"gbj\d", r"db10\d", r"mb\d+[fs]", r"df\d+[ms]", r"w0\d"],
    # transistors
    "bjt": [r"bc\d{3}", r"bd\d{3}", r"2n2222", r"2n2907", r"2n390[46]", r"2n555[01]", r"2n3055", r"s80[45]0", r"s855\d",
            r"s901\d", r"2sc\d", r"2sa\d", r"2sd\d", r"2sb\d", r"tip\d", r"mje\d", r"mmbt\d", r"kt\d{3}", r"кт\d{3}", r"c1815", r"a1015"],
    "mosfet": [r"irf\d", r"irl\w*\d", r"irfz", r"ao\d{4}", r"si2\d{3}", r"2n7000", r"2n7002", r"bs1[37]0", r"fqp\d",
               r"stp\d+n", r"bss\d", r"ipp\d", r"fdn\d", r"aon\d", r"dmg\d"],
    "igbt": [r"irg\w*\d", r"fga\d", r"fgh\d", r"ikw\d", r"gt\d+[nj]\d"],
    "jfet": [r"j20[1-3]", r"j11[1-3]", r"j310", r"2n545[789]", r"2n381[69]", r"bf245", r"mpf102", r"2sk\d"],
    # ICs
    "opamps": [r"lm358", r"lm324", r"lm741", r"ua741", r"tl0[78]\d", r"ne553[24]", r"opa\d", r"mcp60\d", r"ad8\d{2}",
               r"lm833", r"lm2904", r"rc4558", r"lmv3\d\d", r"tlv\d"],
    "comparators": [r"lm393", r"lm339", r"lm311", r"lm2903", r"lm2901"],
    "timer-ics": [r"ne55[56]", r"lm555", r"icm7555", r"tlc555", r"na555", r"cd4060"],
    "logic": [r"74(hc|hct|ls|lvc|ahc|ac|f|als)?\d{2,3}", r"sn74", r"cd40\d\d", r"hef40\d\d", r"к155", r"к561"],
    "drivers": [r"uln200\d", r"uln280\d", r"l29[38]", r"l9110", r"a4988", r"drv\d", r"tmc\d", r"ir210\d", r"ir211\d",
                r"tb6612", r"tb6600", r"tb6560", r"mx1508", r"tc442\d"],
    "rtc": [r"ds1307", r"ds3231", r"ds1302", r"pcf8563", r"pcf8523", r"rx8025"],
    "memory": [r"24c\d", r"24lc\d", r"24aa\d", r"at24c", r"25q\d", r"w25q\d", r"at25", r"93c\d", r"23lc", r"fm24", r"is62"],
    "adc-dac": [r"ads1\d{3}", r"mcp3\d{3}", r"mcp4\d{3}", r"pcf8591", r"hx711", r"ad7\d{2,3}", r"pcm510\d", r"es9\d{3}"],
    "interface-ics": [r"max232", r"max3232", r"max485", r"max3485", r"sp3485", r"ch340", r"ch341", r"cp210\d", r"ft232",
                      r"pl2303", r"sn65", r"mcp2515", r"tja10\d\d", r"pca9685", r"pcf8574", r"mcp23017", r"tca9548"],
    "optocouplers": [r"pc817", r"el817", r"moc30\d\d", r"6n13[5-9]", r"tlp\d", r"4n2[5-8]", r"4n3[5-7]", r"h11", r"ltv\d"],
    "audio-ics": [r"pam840\d", r"tda\d", r"lm386", r"lm4\d{3}", r"tpa\d", r"max9\d{3}", r"pt2399", r"tpa3\d{3}", r"xpt\d"],
    # microcontrollers
    "avr": [r"atmega\d", r"attiny\d", r"atxmega", r"at90", r"avr\d"],
    "stm32": [r"stm32", r"stm8", r"gd32", r"ch32"],
    "esp": [r"esp32", r"esp8266", r"esp-\d", r"esp-?wroom", r"esp-?01"],
    "pic": [r"pic1[0268]", r"pic24", r"pic32", r"dspic"],
    "rp2040": [r"rp2040", r"rp2350"],
    # power supply
    "linear-regs": [r"(lm|l|ka|mc)?78\d\d", r"(lm|l)?78l\d\d", r"(lm|l)?79\d\d", r"lm317", r"lm337", r"lm350", r"lm338"],
    "ldo": [r"ams1117", r"lm1117", r"ld1117", r"mcp170\d", r"ht7[35]\d\d", r"xc620\d", r"me6211", r"rt9013", r"ap2112",
            r"lp298\d", r"mic5219", r"spx3819", r"tlv7\d"],
    "dc-dc": [r"lm259\d", r"lm257\d", r"mp1584", r"mp2307", r"mt3608", r"xl60\d\d", r"xl40\d\d", r"tps5\d", r"tps6\d",
              r"mc34063", r"sx1308", r"lm2733", r"ap3012"],
    "vrefs": [r"tl431", r"tl432", r"lm4040", r"lm385", r"ref30\d\d", r"ref50\d\d", r"adr\d"],
    "chargers": [r"tp405\d", r"tp4057", r"mcp7383\d", r"bq2\d", r"ip5306", r"cn3791", r"lt\d{4}.*charg"],
    # other
    "leds-addressable": [r"ws281\d", r"ws2813", r"sk6812", r"apa10\d", r"sk9822"],
    "resistor-arrays": [r"sip-?\d+", r"a\d{2,3}-?\d{3}[jg]?\b", r"4d0[23]"],
    "caps-film": [r"\bx2\b", r"\by2\b", r"mkp\d*", r"mkt\d*", r"cbb\d*"],
    "pots": [r"\b[abc]\d+k\b", r"wh148", r"rv09", r"r09\d", r"16 ?mm pot"],
    "trimmers": [r"3296", r"3362", r"3006", r"rm065", r"wiw3296"],
    "encoders": [r"ec1[12]", r"ky-?040"],
    "relays": [r"srd-?\d", r"hk\d+f", r"jqc-?\d", r"songle", r"g5le", r"hfd\d"],
    "connectors": [r"pls-?\d", r"pbs-?\d", r"\bpls\b", r"\bpbs\b", r"jst", r"xh-?2\.54", r"\bxh\d", r"ph-?2\.0",
                   r"type-?c", r"micro-?usb", r"mini-?usb", r"idc-?\d", r"kf301", r"dg301", r"dc-?jack", r"5\.5 ?x ?2\.[15]",
                   r"xt60", r"xt30", r"rj45", r"sma-?k", r"ipex", r"u\.fl"],
    "inductors-smd": [r"\bcd(32|43|54|75)\b", r"\bnr\d{4}", r"\bcdrh"],
    "supercaps": [r"supercap"],
    "sensors": [r"ds18b20", r"dht\d\d", r"am2302", r"bme\d{3}", r"bmp\d{3}", r"mpu\d{4}", r"hc-?sr04", r"lm35", r"tmp\d{2,3}",
                r"ina2\d\d", r"acs7\d\d", r"ntc", r"ptc", r"ldr", r"hall", r"a3144", r"ss49e", r"max3010\d", r"vl53", r"sht\d"],
    "modules": [r"hc-?0[56]", r"nrf24", r"sx127\d", r"ra-?02", r"sim800", r"neo-?\dm", r"hc-?12", r"cc1101"],
    "displays": [r"ssd13\d\d", r"sh1106", r"st77\d\d", r"ili9\d{3}", r"lcd1602", r"lcd2004", r"hd44780", r"max7219", r"tm163\d"],
    "crystals": [r"\d+(\.\d+)?\s*m(hz|гц)", r"32\.768"],
}

WORDS: dict[str, list[str]] = {
    # roots: units, the package and the marking narrow them down to a subcategory
    "resistors": ["резистор", "resistor", "опір", "resistencia"],
    "resistors-power": ["цементн", "cement", "дротян", "проволочн", "wirewound", "шунт", "shunt", "потужн", "мощн", "bobinad"],
    "resistor-arrays": ["збірк", "сборк", "array", "network", "red de resist"],
    "capacitors": ["конденсатор", "кондер", "capacitor", "cap", "condensador"],
    "caps-ceramic": ["керамік", "ceramic", "mlcc", "cerámic"],
    "caps-electrolytic": ["електроліт", "электролит", "electrolytic", "elko", "electrolític"],
    "caps-tantalum": ["тантал", "tantalum", "tántalo"],
    "caps-film": ["плівков", "пленочн", "film", "mkp", "mkt", "cbb", "poliéster"],
    "supercaps": ["іоністор", "ионистор", "supercap", "ультраконденсатор", "supercondensador"],
    "inductors": ["дросель", "дроссель", "inductor", "індуктивн", "индуктивн", "choke", "котушк", "катушк", "bobina", "inductancia"],
    "transformers": ["трансформатор", "transformer", "transformador"],
    "pots": ["потенціометр", "потенциометр", "potentiometer", "pot", "змінний", "переменный", "potenciómetro", "potenciometro"],
    "trimmers": ["підстроювальн", "подстроечн", "trimmer", "trimpot", "preset"],
    "encoders": ["енкодер", "энкодер", "encoder"],
    "diodes": ["діод", "диод", "diode", "diodo"],
    "bridges": ["міст", "мост", "bridge", "діодний міст", "диодный мост", "puente"],
    "diodes-rectifier": ["випрямн", "выпрямит", "rectifier", "rectificador"],
    "diodes-schottky": ["шотткі", "шоттки", "schottky"],
    "zeners": ["стабілітрон", "стабилитрон", "zener", "зенер"],
    "leds": ["світлодіод", "светодиод", "led", "diodo led"],
    "led-displays": ["семисегмент", "7-segment", "7 сегмент", "матриц", "індикатор", "индикатор", "7 segmentos", "matriz"],
    "transistors": ["транзистор", "transistor", "transistores"],
    "bjt": ["npn", "pnp", "біполярн", "биполярн"],
    "mosfet": ["мосфет", "mosfet", "польов", "полев", "n-channel", "p-channel"],
    "opamps": ["операційн", "операционн", "opamp", "op-amp", "оу", "operacional"],
    "ics": ["мікросхема", "микросхема", "chip", "circuito integrado"],
    "mcu": ["мікроконтролер", "микроконтроллер", "microcontroller", "mcu", "контролер", "microcontrolador"],
    "power": ["стабілізатор", "стабилизатор", "regulator", "regulador"],
    "linear-regs": ["кренка", "лінійн", "линейн", "linear"],
    "ldo": ["low dropout"],
    "dc-dc": ["перетворювач", "преобразователь", "buck", "boost", "dc-dc", "step-down", "step-up", "convertidor"],
    "chargers": ["зарядк", "зарядн", "charger", "cargador"],
    "crystals": ["кварц", "crystal", "резонатор", "resonator", "осцилятор", "oscillator", "cristal", "resonador", "oscilador"],
    "relays": ["реле", "relay", "relé"],
    "switches": ["кнопк", "мікрокнопк", "микрокнопк", "button", "перемикач", "переключатель", "switch", "тумблер", "тактова", "тактовая",
                 "pulsador", "interruptor", "botón", "conmutador"],
    "connectors": ["роз'єм", "разъем", "connector", "гребінк", "гребенк", "header", "штирі", "штыри", "pin header", "клемник", "terminal", "jst", "dupont",
                   "usb", "штекер", "гніздо", "гнездо", "jack", "conector", "bornera", "tira de pines"],
    "fuses": ["запобіжник", "предохранитель", "fuse", "полізапобіжник", "polyfuse", "самовідновлюван", "самовосстанавл", "fusible"],
    "sensors": ["датчик", "sensor", "термистор", "терморезистор", "фоторезистор"],
    "modules": ["модуль", "module", "плата", "board", "shield", "arduino", "breakout", "módulo"],
    "displays": ["дисплей", "display", "екран", "экран", "lcd", "oled", "tft", "pantalla"],
    "optocouplers": ["оптопар", "optocoupler", "оптрон", "optoacoplador"],
    "memory": ["eeprom", "flash", "пам'ять", "память", "memoria"],
    "rtc": ["годинник", "часы", "rtc", "reloj"],
}

# package: SMD or through-hole (for categories that have both variants)
SMD_PACKAGES = r"(0201|0402|0603|0805|1206|1210|1812|2010|2512|sot-?\d+|sod-?\d+|soic|sop|ssop|tssop|qfn|qfp|lqfp|tqfp|msop|dfn|smd|smt|sma|smb|smc|melf|minimelf|d2pak|dpak)"
THT_PACKAGES = r"(to-?92|to-?220|to-?247|to-?3p?|dip-?\d*|pdip|do-?41|do-?35|do-?201|tht|вивідн|выводн|axial|radial)"
SMD_SLUGS = {"resistors-smd", "inductors-smd", "leds-smd"}
THT_SLUGS = {"resistors-tht", "inductors-tht", "leds-tht"}
