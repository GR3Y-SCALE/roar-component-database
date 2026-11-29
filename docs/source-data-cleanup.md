# Source data cleanup (for later)

Problems found in the perseus-v3 KiCad projects while building RECD's first real import (2026-11-29).
Fixing the schematics is out of scope for RECD for now. RECD works around the worst problems with
hand fixes in `extractor/perseus-v3.toml` (`[[fix]]` entries). When a schematic gets fixed, delete its
`[[fix]]`. The extractor warns about any fix that no longer changes anything.

Refs below are from the branches RECD reads: smol-brain-board `feat/smol-brain-v1.1`, enc-encoder
`main`, dc-motor-driver `feat/pcb/enc-board-revision-V3R1`, CAN_Splitter `feat/pcb/m8-can-v2`, and
SPACE-RESOURCES-CONTROL `space-resources`.

## Wrong data (has a `[[fix]]` in RECD)

| Board | Refs | Problem | RECD fix |
|---|---|---|---|
| smol-brain-board | CRX1 | Value LTST-C190GKT (green), but the MPN and DigiKey PN fields say LTST-C190KRKT (red) | MPN set to LTST-C190GKT, DigiKey PN cleared |
| smol-brain-board | CTX1 | Value LTST-C190KSKT (yellow), but the MPN and DigiKey PN fields say LTST-C190KRKT | MPN set to LTST-C190KSKT, DigiKey PN cleared |
| space-resources-control | J2 | Value XT30PW-F on a generic `Conn_01x02_Socket` symbol, no MPN field | MPN set from the Value |
| space-resources-control | J3 | Value OQ0332510000G, no MPN field | MPN set from the Value |

Fixed automatically by the extractor: smol-brain-board L1's MPN is `HPC 4018NF-4R7M`, with a stray space.

## Wrong or inconsistent data, not fixed

- **Push switches (smol-brain-board BOOT1/RST1, enc-encoder RST1/RUN1).** Smol's MPN field says
  GSPTS004302, but the DigiKey PN both boards use (CKN12324-1/-2-ND) is a C&K PTS636SKG25SMTR LFS
  according to DigiKey. The footprint is a third part again (SW_SPST_CK_RS282G05A3). Work out which
  switch is actually fitted.

- **Footprint vs part size.** smol-brain-board R19 is on an 0402 footprint, but its MPN is the 0603
  RC0603FR-0710KL. On enc-encoder R18 and dc-motor-driver R16–R21, 0603 footprints carry 0805 DigiKey
  parts (13-RC0805FR-7W…). R17 and R18 on smol have the Value "Resistor 1k 0603" but an 0402 footprint
  and MPN.
- **Same part, different footprints.**
  - ESDA5V3L uses SOT-23-3 on enc-encoder D1 and SOT-416 on smol-brain-board D6.
  - DRV8874PWPR uses KiCad's HTSSOP-16 on dc-motor-driver and TI's PWP0016J_N on space-resources-control.
  - The M8 socket 54-00274 has two footprints: TENSILITY_54-00274 (CAN Splitter) and
    Tensility_M8_Socket_4P_Shielded_A (dc-motor-driver, space-resources-control).
- **space-resources-control J4:** the Value says OQ0232510000G (2-pin), but the symbol and footprint
  are the 3-pin OQ0332.
- **dc-motor-driver J1:** the Value is `~`. Its MPN only comes through because the CAN Splitter lists
  the same DigiKey PN with an MPN.
- **enc-encoder C25** uses the `C_100n_50V_0603` symbol on an 0402 footprint.
- **Descriptions:** smol-brain-board J1's description field holds a DigiKey PN (12401610E4#2ATR-ND).
- **dc-motor-driver V3R1** still says rev V2R1 in its title block.

## Missing data

The DigiKey lookup (2026-11-29) filled in MPNs, manufacturers and cut-tape PNs for every part it
found. These are still open, and each one's Notes in the viewer say what DigiKey offered:

- **Kept as the schematics record them, without DigiKey data (decided 2026-11-29):** 2N7002
  (dc-motor-driver Q1/Q2), Si2371EDS (Q3/Q4), INA238 and SMAJ51CA (space-resources-control U2, D1).
  Each matches several DigiKey products, and RECD records what was used rather than picking one
  (`digikey = false` in the config).
- **Not sold by DigiKey:** XT30PW-F, and the Pololu DRV8825 breakout (A1).
- **enc-encoder and dc-motor-driver** still have no MPN or manufacturer fields in the schematics.
  RECD gets them from DigiKey now, but the schematics would be better with them.
- **space-resources-control** has no DigiKey PNs. Q1/Q2 carry a JLCPCB part number (C2864118),
  which RECD doesn't store.
- **smol-brain-board** lists tape & reel DigiKey PNs. RECD switches to cut tape automatically.
- **No part number at all**, so these aren't in RECD:
  - dc-motor-driver: J2 (XT90), J4 (2-pin header), and the 10k pull-ups R22–R38.
  - smol-brain-board: J7 (PROGRAM header).
  - CAN Splitter: SW1 (DIP switch) and J5/J6.
  - space-resources-control: J1 (XT90), J4, and several resistors and caps.
- **Field names differ by board.** smol uses `manufacturer` / `manufactuer part number` /
  `distributors part number`. enc and dc-motor use `Supplier*`. CAN Splitter uses `MPN` /
  `DigiKey_Part_Number` / `digikey_part_num`. A shared set (say `MPN`, `Manufacturer`, `DigiKey`)
  would let the extractor drop most of its alias list.

## Library tables

- `sym-lib-table` URIs contain `${KIPRJMOD} /../libraries` with a stray space (dc-motor-driver,
  enc-encoder).
- dc-motor-driver uses `ComponentLibrary:anytek_plug_terminal` for J1, but `ComponentLibrary` isn't
  in its `sym-lib-table` (the file exists in `hardware/libraries`). Its `sym-lib-table` also lists a
  `54-00274.kicad_sym` that doesn't exist.
- dc-motor-driver's `fp-lib-table` has `ConnectorsOther` twice, at two absolute paths from
  people's own machines (one Windows, one Linux), instead of `${KIPRJMOD}/../libraries`.
- smol-brain-board's `sym-lib-table` points at a missing `Smol Brain Board-altium-import.kicad_sym`.
  The project also has lock files (`~*.lck`) committed.
- space-resources-control has a symbol library named `2026-08-09_05-32-04` (an import that was never
  renamed).

## RECD follow-ups

- Part ids come from the schematic: the MPN, or the DigiKey PN when there's no MPN (`dk-732-8511`).
  MPNs filled in by DigiKey don't change ids. Adding an MPN to a schematic does, so after editing a
  schematic, check the extractor's warnings for `[parts.<id>]` settings that no longer match.
- Library zips aren't built yet.
