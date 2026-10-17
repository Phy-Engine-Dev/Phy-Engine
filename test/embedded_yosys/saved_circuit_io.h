#pragma once
#include <phy_engine/phy_lab_wrapper/pe_sim.h>

#include <cstdint>
#include <filesystem>
#include <map>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <vector>

// Public labelled physical IO, independent of the synthesizer's JSON importer.
class saved_circuit_io
{
    using experiment = phy_engine::phy_lab_wrapper::experiment;
    experiment ex_;
    phy_engine::phy_lab_wrapper::pe::circuit circuit_;
    struct part { std::string id; unsigned low{}, width{1}; };
    std::map<std::string, std::vector<part>> inputs_, outputs_;
public:
    explicit saved_circuit_io(std::filesystem::path const& path,
                              std::unordered_map<std::string, std::uint64_t> const& initial_inputs = {})
        : ex_(experiment::load(path))
    {
        for(auto const& element : ex_.elements())
        {
            auto const& data = element.data();
            if(!data.contains("Label") || !data["Label"].is_string()) { continue; }
            auto const model = data.value("ModelID", "");
            bool const input = model == "Logic Input" || model == "8bit Input";
            if(!input && model != "Logic Output" && model != "Eight Bit Display" && model != "8bit Display") { continue; }
            auto const label = data["Label"].get<std::string>();
            auto const open = label.find('[');
            part port{element.identifier()};
            if(open != std::string::npos)
            {
                auto const colon = label.find(':', open);
                if(colon == std::string::npos) { port.low = std::stoul(label.substr(open+1)); }
                else
                {
                    auto const high = std::stoul(label.substr(open+1, colon-open-1));
                    port.low = std::stoul(label.substr(colon+1));
                    if(high < port.low) { throw std::runtime_error("ascending physical IO label unsupported"); }
                    port.width = static_cast<unsigned>(high-port.low+1);
                }
            }
            (input ? inputs_ : outputs_)[label.substr(0, open)].push_back(std::move(port));
        }
        for(auto const& [name, value] : initial_inputs) { set(name, value); }
        circuit_ = phy_engine::phy_lab_wrapper::pe::circuit::build_from(ex_);
        circuit_.set_analyze_type(PHY_ENGINE_ANALYZE_TR);
        circuit_.set_tr(1e-9, 1e-9);
        circuit_.analyze();
        settle();
    }
    void set(std::string const& name, std::uint64_t value)
    {
        for(auto const& port : inputs_.at(name))
        {
            auto const mask = (std::uint64_t{1} << port.width)-1;
            ex_.get_element(port.id).data()["Properties"][port.width == 1 ? "开关" : "十进制"] = (value >> port.low) & mask;
        }
    }
    void settle()
    {
        circuit_.sync_inputs_from_pl(ex_);
        circuit_.digital_clk();
        circuit_.write_back_to_pl(ex_, circuit_.sample_now());
    }
    std::uint64_t read(std::string const& name) const
    { return read_masked(name, ~std::uint64_t{}); }
    std::uint64_t read_masked(std::string const& name, std::uint64_t mask) const
    {
        using logic = phy_engine::model::digital_node_statement_t;
        std::uint64_t value{};
        for(auto const& port : outputs_.at(name))
        {
            for(unsigned pin{}; pin < port.width; ++pin)
            {
                auto const bit = port.low + port.width - 1 - pin;
                if(bit >= 64) { throw std::runtime_error("physical output exceeds 64 bits"); }
                if(((mask >> bit) & 1u) == 0) { continue; }
                auto const state = circuit_.logic_state(port.id, pin);
                if(state != logic::false_state && state != logic::true_state)
                { throw std::runtime_error("nonbinary saved circuit output " + name + " at bit " + std::to_string(bit)); }
                if(state == logic::true_state) { value |= std::uint64_t{1} << bit; }
            }
        }
        return value;
    }
};
