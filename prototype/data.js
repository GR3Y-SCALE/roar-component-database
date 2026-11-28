/*
 * Sample data for the viewer prototype: five parts from the perseus-v3 boards.
 *
 * Real values, taken from the schematics with kicad-cli 10.0.8 on 2026-11-29:
 *   MPN, manufacturer, description, symbol, footprint, datasheet, DigiKey PN
 *   and packaging, and which boards use each part (refdes, qty per board).
 *   Manufacturer for DRV8874PWPR and SP3485CN was missing in the schematic and
 *   was filled in from the datasheet link.
 * Picked by hand: class/category, and which parts carry mozz_choice (placeholders;
 *   set it on whichever parts you actually rate).
 * Made up (placeholders until the DigiKey API is wired in):
 *   stock, price breaks, fetched_at.
 *
 * The shape is a first guess at the import format: a list of projects, and a
 * list of parts with each part's per-project usage nested inside it.
 */
window.RECD_DATA = {
  sample: true,
  projects: [
    { id: "smol-brain-board", name: "Smol Brain Board", repo: "perseus-v3", path: "hardware/smol-brain-board" },
    { id: "enc-encoder",      name: "enc-encoder",      repo: "perseus-v3", path: "hardware/enc-encoder" },
    { id: "dc-motor-driver",  name: "dc-motor-driver",  repo: "perseus-v3", path: "hardware/dc-motor-driver" }
  ],
  parts: [
    {
      id: "esp32-s3-wroom-1-n8",
      mpn: "ESP32-S3-WROOM-1-N8",
      manufacturer: "Espressif Systems",
      class: "Active",
      category: "RF module",
      description: "RF Module, ESP32-S3 SoC, Wi-Fi 802.11b/g/n, Bluetooth, BLE, 32-bit, 3.3V, onboard antenna, SMD",
      symbol: "RF_Module:ESP32-S3-WROOM-1",
      footprint: "RF_Module:ESP32-S3-WROOM-1",
      datasheet: "https://www.espressif.com/sites/default/files/documentation/esp32-s3-wroom-1_wroom-1u_datasheet_en.pdf",
      library: { symbol: "KiCad stock", footprint: "KiCad stock", model3d: true, zip: null },
      previews: { symbol: "previews/esp32-s3-wroom-1-n8-sym.svg", footprint: "previews/esp32-s3-wroom-1-n8-fp.svg", thumb: "previews/esp32-s3-wroom-1-n8-thumb.svg" },
      usage: [
        { project: "smol-brain-board", refs: "U1", qty: 1 }
      ],
      digikey: {
        pn: "5407-ESP32-S3-WROOM-1-N8TR-ND",
        packaging: "Tape & reel",
        stock: 2315,
        price_breaks: [[1, 5.06], [10, 4.66], [100, 4.21], [650, 3.87]],
        fetched_at: "2026-11-28T03:00:00Z"
      },
      notes: "Only a tape & reel DigiKey PN in the schematic. Cut tape is probably what you'd buy for a prototype run."
    },
    {
      id: "drv8874pwpr",
      mozz_choice: true,
      mpn: "DRV8874PWPR",
      manufacturer: "Texas Instruments",
      class: "Active",
      category: "Motor driver",
      description: "H-Bridge Motor Driver, HTSSOP-16",
      symbol: "PMIC_MotorDriver:DRV8874PWPR",
      footprint: "Package_SO:HTSSOP-16-1EP_4.4x5mm_P0.65mm_EP3.4x5mm_Mask2.66x2.46mm_ThermalVias",
      datasheet: "https://www.ti.com/lit/gpn/drv8874",
      library: { symbol: "Project-local (hardware/libraries)", footprint: "KiCad stock", model3d: true, zip: null },
      previews: { symbol: "previews/drv8874pwpr-sym.svg", footprint: "previews/drv8874pwpr-fp.svg", thumb: "previews/drv8874pwpr-thumb.svg" },
      usage: [
        { project: "dc-motor-driver", refs: "U1–U6", qty: 6 }
      ],
      digikey: {
        pn: "296-DRV8874PWPRCT-ND",
        packaging: "Cut tape",
        stock: 8904,
        price_breaks: [[1, 3.03], [10, 2.20], [100, 1.62], [250, 1.45]],
        fetched_at: "2026-11-28T03:00:00Z"
      },
      notes: ""
    },
    {
      id: "sp3485cn",
      mpn: "SP3485CN",
      manufacturer: "MaxLinear",
      class: "Active",
      category: "Interface",
      description: "3.3V Low Power Half-Duplex RS-485 Transceiver 10Mbps, SOIC-8",
      symbol: "Interface_UART:SP3485CN",
      footprint: "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
      datasheet: "https://www.maxlinear.com/Document/index?id=22069&productId=513",
      library: { symbol: "KiCad stock", footprint: "KiCad stock", model3d: true, zip: null },
      previews: { symbol: "previews/sp3485cn-sym.svg", footprint: "previews/sp3485cn-fp.svg", thumb: "previews/sp3485cn-thumb.svg" },
      usage: [
        { project: "dc-motor-driver", refs: "U7, U8", qty: 2 },
        { project: "enc-encoder",     refs: "U4",     qty: 1 }
      ],
      digikey: {
        pn: "1016-1816-1-ND",
        packaging: "Cut tape",
        stock: 0,
        price_breaks: [[1, 2.09], [10, 1.88], [100, 1.55]],
        fetched_at: "2026-11-28T03:00:00Z"
      },
      notes: "MPN taken from the Value field; check the orderable suffix (e.g. -L/TR)."
    },
    {
      id: "ap63203wu-7",
      mozz_choice: true,
      mpn: "AP63203WU-7",
      manufacturer: "Diodes Incorporated",
      class: "Active",
      category: "Power",
      description: "2A, 1.1MHz Buck DC/DC Converter, fixed 3.3V output voltage, TSOT-23-6",
      symbol: "Regulator_Switching:AP63203WU",
      footprint: "Package_TO_SOT_SMD:TSOT-23-6",
      datasheet: "https://www.diodes.com/assets/Datasheets/AP63200-AP63201-AP63203-AP63205.pdf",
      library: { symbol: "KiCad stock", footprint: "KiCad stock", model3d: true, zip: null },
      previews: { symbol: "previews/ap63203wu-7-sym.svg", footprint: "previews/ap63203wu-7-fp.svg", thumb: "previews/ap63203wu-7-thumb.svg" },
      usage: [
        { project: "smol-brain-board", refs: "VR1", qty: 1 },
        { project: "enc-encoder",      refs: "VR1", qty: 1 }
      ],
      digikey: {
        pn: "AP63203WU-7DICT-ND",
        packaging: "Cut tape",
        stock: 61220,
        price_breaks: [[1, 0.98], [10, 0.66], [100, 0.48], [500, 0.41]],
        fetched_at: "2026-11-28T03:00:00Z"
      },
      notes: "Smol Brain Board lists the tape & reel PN (AP63203WU-7DITR-ND); enc-encoder lists cut tape."
    },
    {
      id: "hpc4018nf-4r7m",
      mpn: "HPC4018NF-4R7M",
      manufacturer: "TAI-TECH Advanced Electronics",
      class: "Passive",
      category: "Inductor",
      description: "Inductor",
      symbol: "Device:L",
      footprint: "Inductor_SMD:L_Taiyo-Yuden_MD-4040",
      datasheet: "https://mm.digikey.com/Volume0/opasdata/d220001/medias/docus/7989/HPC4018NF.PDF",
      library: { symbol: "KiCad stock", footprint: "KiCad stock", model3d: true, zip: null },
      previews: { symbol: "previews/hpc4018nf-4r7m-sym.svg", footprint: "previews/hpc4018nf-4r7m-fp.svg", thumb: "previews/hpc4018nf-4r7m-thumb.svg" },
      usage: [
        { project: "smol-brain-board", refs: "L1", qty: 1 },
        { project: "enc-encoder",      refs: "L1", qty: 1 }
      ],
      digikey: {
        pn: "4816-HPC4018NF-4R7MCT-ND",
        packaging: "Cut tape",
        stock: 412,
        price_breaks: [[1, 0.42], [10, 0.30], [100, 0.20]],
        fetched_at: "2026-11-28T03:00:00Z"
      },
      notes: ""
    }
  ]
};
