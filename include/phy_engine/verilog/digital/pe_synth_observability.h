#pragma once

#include <cstddef>
#include <cstdint>
#include <limits>
#include <unordered_map>
#include <vector>

#include <fast_io/fast_io_dsal/string_view.h>

#include "../../netlist/operation.h"

namespace phy_engine::verilog::digital::details
{
    // Only these built-in digital cells have a known pin layout and no effects
    // outside their output nodes. An unfamiliar name or layout remains opaque.
    [[nodiscard]] inline ::std::uint16_t observability_output_mask(::fast_io::u8string_view name, ::std::size_t count) noexcept
    {
        if(name == u8"INPUT" && count == 1) { return 1u; }
        if((name == u8"YES" || name == u8"NOT" || name == u8"IS_UNKNOWN" || name == u8"TICK_DELAY") && count == 2) { return 2u; }
        if((name == u8"AND" || name == u8"OR" || name == u8"XOR" || name == u8"XNOR" || name == u8"NAND" || name == u8"NOR" ||
            name == u8"IMP" || name == u8"NIMP" || name == u8"CASE_EQ" || name == u8"TRI" || name == u8"RESOLVE2" ||
            name == u8"DFF" || name == u8"DLATCH") && count == 3)
        {
            return 4u;
        }
        if(name == u8"DFF_ARSTN" && count == 4) { return 8u; }
        if((name == u8"HALF_ADDER" || name == u8"HALF_SUB") && count == 4) { return 12u; }
        if((name == u8"FULL_ADDER" || name == u8"FULL_SUB") && count == 5) { return 24u; }
        if(name == u8"MUL2" && count == 8) { return 240u; }
        return 0u;
    }

    // Trace backwards from observable nodes and opaque cells rather than
    // deleting only leaves. This also removes entire unobserved state cycles.
    // The approach follows the input-cone traversal in Yosys opt_clean; no
    // two-state assumptions, timing changes, or constant-state proofs are used.
    [[nodiscard]] inline bool optimize_observable_models_in_pe_netlist(
        ::phy_engine::netlist::netlist& nl,
        ::std::vector<::phy_engine::model::node_t*> const& protected_nodes) noexcept
    {
        constexpr auto no_edge = ::std::numeric_limits<::std::size_t>::max();
        struct cell
        {
            ::phy_engine::netlist::model_pos pos{};
            ::phy_engine::model::model_base* model{};
            ::std::uint16_t output_mask{};
            bool live{};
        };
        struct driver_edge
        {
            ::std::size_t cell_index{};
            ::std::size_t next{no_edge};
        };

        ::std::vector<cell> cells{};
        ::std::vector<driver_edge> edges{};
        ::std::unordered_map<::phy_engine::model::node_t*, ::std::size_t> drivers{};
        ::std::vector<::std::size_t> pending{};
        auto const count = ::phy_engine::netlist::get_num_of_model(nl);
        cells.reserve(count);
        edges.reserve(count);
        drivers.reserve(count);
        pending.reserve(count);

        for(::std::size_t chunk{}; chunk < nl.models.size(); ++chunk)
        {
            auto& block = nl.models.index_unchecked(chunk);
            for(::std::size_t index{}; block.begin + index < block.curr; ++index)
            {
                auto& model = block.begin[index];
                if(model.type != ::phy_engine::model::model_type::normal || model.ptr == nullptr) { continue; }
                auto const name = model.ptr->get_model_name();
                auto const pins = model.ptr->generate_pin_view();
                auto const mask = model.ptr->get_device_type() == ::phy_engine::model::model_device_type::digital
                                      ? observability_output_mask(name, pins.size)
                                      : 0u;
                auto const id = cells.size();
                bool const root = mask == 0u || (name == u8"INPUT" && !model.name.empty());
                cells.push_back(cell{{index, chunk}, __builtin_addressof(model), static_cast<::std::uint16_t>(mask), root});
                if(root) { pending.push_back(id); }
                for(::std::size_t pin{}; pin < pins.size; ++pin)
                {
                    if(mask == 0u || (mask & (1u << pin)) == 0u) { continue; }
                    auto* node = pins.pins[pin].nodes;
                    if(node == nullptr) { continue; }
                    auto [it, inserted] = drivers.try_emplace(node, no_edge);
                    (void)inserted;
                    edges.push_back(driver_edge{id, it->second});
                    it->second = edges.size() - 1u;
                }
            }
        }

        auto mark_drivers = [&](::phy_engine::model::node_t* node) noexcept
        {
            if(node == nullptr) { return; }
            auto const it = drivers.find(node);
            if(it == drivers.end()) { return; }
            for(auto edge = it->second; edge != no_edge; edge = edges[edge].next)
            {
                auto const id = edges[edge].cell_index;
                if(cells[id].live) { continue; }
                cells[id].live = true;
                pending.push_back(id);
            }
        };
        for(auto* node: protected_nodes) { mark_drivers(node); }

        for(::std::size_t index{}; index < pending.size(); ++index)
        {
            auto const& current = cells[pending[index]];
            auto const pins = current.model->ptr->generate_pin_view();
            for(::std::size_t pin{}; pin < pins.size; ++pin)
            {
                // All pins of opaque/analog cells may be inputs. Known cells
                // propagate observability through data, clocks and controls.
                if(current.output_mask != 0u && (current.output_mask & (1u << pin)) != 0u) { continue; }
                mark_drivers(pins.pins[pin].nodes);
            }
        }

        bool changed{};
        for(auto const& current: cells)
        {
            if(!current.live && ::phy_engine::netlist::delete_model(nl, current.pos)) { changed = true; }
        }
        return changed;
    }
}
