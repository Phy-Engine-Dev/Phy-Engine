#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <string_view>
#include <vector>

namespace phy_engine::netlist { struct netlist; }
namespace phy_engine::model { struct node_t; }

enum class yosys_port_direction { input, output, inout };

struct yosys_port_bit
{
    std::string name{};
    std::string base{};
    yosys_port_direction direction{};
    std::int64_t index{};
    std::size_t width{};
    phy_engine::model::node_t* node{};
};

struct yosys_netlist_result
{
    std::string top{};
    std::vector<yosys_port_bit> ports{}; // Declaration order from JSON; bits are least significant first.
    std::size_t cells{};
    std::size_t models{}; // Imported logic and constant drivers; excludes caller-created external I/O.
    std::vector<std::string> warnings{};
};

// Import a flattened, technology-mapped Yosys JSON netlist without parsing HDL.
// The caller creates named INPUT/OUTPUT devices on the returned port nodes.
// Invalid or unsupported cells throw std::runtime_error; discard the netlist on failure.
yosys_netlist_result import_yosys_netlist(
    phy_engine::netlist::netlist& netlist,
    std::string_view netlist_json,
    std::string_view top = {});
