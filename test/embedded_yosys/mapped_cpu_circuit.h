#pragma once

#include "../../src/yosys_netlist.h"
#include <phy_engine/phy_engine.h>

#include <cstdint>
#include <stdexcept>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>

// Reusable gate-level runner. It imports only Yosys JSON and uses the same PE
// primitives as the production mapper; no HDL is parsed by the PE frontend.
class mapped_cpu_circuit
{
    using logic = phy_engine::model::digital_node_statement_t;
    phy_engine::circult circuit_{};
    std::unordered_map<std::string, std::vector<phy_engine::model::model_base*>> inputs_{};
    std::unordered_map<std::string, std::vector<phy_engine::model::node_t*>> outputs_{};
public:
    yosys_netlist_result imported{};

    mapped_cpu_circuit(std::string_view json, std::string_view top,
                       std::unordered_map<std::string, std::uint64_t> const& initial_inputs = {})
    {
        circuit_.set_analyze_type(phy_engine::analyze_type::TR);
        circuit_.get_analyze_setting().tr.t_step = 1e-9;
        circuit_.get_analyze_setting().tr.t_stop = 1e-9;
        auto& nl = circuit_.get_netlist();
        imported = import_yosys_netlist(nl, json, top);
        for(auto const& port: imported.ports)
        {
            if(port.direction == yosys_port_direction::input)
            {
                auto const initial = initial_inputs.find(port.base);
                auto const bit = inputs_[port.base].size();
                auto const state = initial != initial_inputs.end() && ((initial->second >> bit) & 1u)
                                     ? logic::true_state : logic::false_state;
                auto* input = phy_engine::netlist::add_model(nl, phy_engine::model::INPUT{.outputA = state}).mod;
                if(input == nullptr || !phy_engine::netlist::add_to_node(nl, *input, 0, *port.node))
                { throw std::runtime_error("cannot connect mapped CPU input " + port.name); }
                inputs_[port.base].push_back(input);
            }
            else if(port.direction == yosys_port_direction::output)
            {
                outputs_[port.base].push_back(port.node); // JSON bit order is LSB first.
            }
            else { throw std::runtime_error("mapped CPU runner requires separate input and output ports"); }
        }
        if(!circuit_.analyze()) { throw std::runtime_error("mapped CPU analysis failed"); }
        settle();
    }

    void set(std::string const& input, std::uint64_t value)
    {
        auto const it = inputs_.find(input);
        if(it == inputs_.end()) { throw std::runtime_error("missing mapped CPU input " + input); }
        if(it->second.size() > 64) { throw std::runtime_error("mapped CPU input exceeds 64 bits"); }
        for(std::size_t bit{}; bit < it->second.size(); ++bit)
        {
            phy_engine::model::variant attribute{};
            attribute.type = phy_engine::model::variant_type::digital;
            attribute.digital = ((value >> bit) & 1u) != 0 ? logic::true_state : logic::false_state;
            if(!it->second[bit]->ptr->set_attribute(0, attribute)) { throw std::runtime_error("cannot set mapped CPU input"); }
        }
    }
    void settle() { circuit_.digital_clk(); }
    bool has_output(std::string const& output) const { return outputs_.contains(output); }
    std::uint64_t read(std::string const& output) const
    { return read_masked(output, ~std::uint64_t{}); }
    std::uint64_t read_masked(std::string const& output, std::uint64_t mask) const
    {
        auto const it = outputs_.find(output);
        if(it == outputs_.end()) { throw std::runtime_error("missing mapped CPU output " + output); }
        if(it->second.size() > 64) { throw std::runtime_error("mapped CPU output exceeds 64 bits"); }
        std::uint64_t value{};
        for(std::size_t bit{}; bit < it->second.size(); ++bit)
        {
            if(((mask >> bit) & 1u) == 0) { continue; }
            auto const state = it->second[bit]->node_information.dn.state;
            if(state != logic::false_state && state != logic::true_state)
            { throw std::runtime_error("nonbinary mapped CPU output " + output + " at bit " + std::to_string(bit)); }
            if(state == logic::true_state) { value |= std::uint64_t{1} << bit; }
        }
        return value;
    }
};
