#pragma once

#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <map>
#include <optional>
#include <string>

struct embedded_yosys_result
{
    std::string netlist_json{};
    // Inspection output only; exporters import netlist_json directly.
    std::string verilog{};
    std::string top{};
    std::size_t cells{};
    std::map<std::string, std::size_t> cell_types{};
    std::uint8_t selected_level{};
    std::string selected_candidate{};
    std::size_t physical_models{};
    // Graph estimates include one external terminal per declared port bit.
    // These are connection counts, not routed length or silicon timing.
    std::size_t estimated_wires{};
    std::size_t max_net_degree{};
};

// Run the linked RTL synthesizer and return its gate netlist as JSON.
// JSON preserves the original top, ports, connections and cell parameters.
// Level N searches the bounded candidate portfolio available at levels 1..N.
// Physical model count is primary; wire count and net degree break area ties.
// Yosys command errors become std::runtime_error with synthesis diagnostics.
embedded_yosys_result synthesize_with_embedded_yosys(
    std::filesystem::path const& input,
    std::optional<std::string> const& top = std::nullopt,
    std::uint8_t optimization_level = 1);
