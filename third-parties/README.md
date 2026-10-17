# Embedded synthesis dependencies

`yosys/` is a source snapshot of [Yosys](https://github.com/YosysHQ/yosys),
commit `37f25dae90177888ac89573be92c3826da71f26e`. It was first downloaded to
`/tmp/phy-engine-yosys-source-20261013` for source inspection, then copied here
with initialized dependencies and without Git metadata. The complete legacy
Phy-Engine Verilog compiler remains in `include/phy_engine/verilog/`.

Pinned upstream submodules:

| Directory | Commit |
| --- | --- |
| `yosys/abc` | `6c5104934c90eb3cdef9ea063318f7588908a185` |
| `yosys/libs/cxxopts` | `4bf61f08697b110d9e3991864650a405b3dd515d` |
| `yosys/libs/fmt` | `a00f82c6b66dcae15503ba19c1598b2733057dea` |
| `yosys/libs/tomlplusplus` | `a43ad3787293f4a46b1d70c0924b5a25d10e79fc` |
| `yosys/libs/boost_regex` | `2b3ac0834f31086c6e3c0e0ceb8516e427d5c39d` |
| `yosys/libs/symfpu` | `5d5e50867437fe5cabd6ab5aad3b3808ec86701f` |

Yosys is ISC licensed; see `yosys/COPYING`. Dependency license notices remain
in their source directories. `BOOST_LICENSE_1_0.txt` supplies the Boost Software
License referenced by the Boost.Regex source headers; it is copied from
`https://www.boost.org/LICENSE_1_0.txt`. ABC contains additional notices for its bundled
solvers and support libraries. Preserve these notices when distributing source
or binaries.

`cmake/EmbeddedYosys.cmake` builds a static, reduced set of Yosys passes and
integrates ABC in the same executable. Slang, Tcl, Python bindings, readline,
zlib, and standalone Yosys/ABC drivers are disabled. The standard Yosys
technology map and Phy-Engine's PhysicsLab map are compiled into the executable
by `scripts/embed_yosys_techmap.py`.

`src/physicslab.genlib` is also embedded. It supplies ABC with PhysicsLab
component costs (one per basic gate, three per expanded MUX). ABC consumes a
private temporary copy during mapping; the bridge cleans it up on normal
completion or recoverable exceptions. Upstream fatal errors terminate the
process directly and can leave temporary files. No runtime library file is
supplied by the user.

The application bridge uses Yosys C++ APIs for parsing, hierarchy elaboration,
synthesis and JSON export. `src/yosys_netlist.cpp` imports that JSON directly
into PE models, and the existing PhysicsLab exporter performs element mapping,
wiring and layout. No generated Verilog is parsed by the legacy compiler.
