#include "yosys_netlist.h"
#include <phy_engine/phy_lab_wrapper/async_reset.h>

#include <phy_engine/netlist/operation.h>
#include <phy_engine/phy_lab_wrapper/utility/json.hpp>
#include <phy_engine/model/models/digital/combinational/d_ff.h>
#include <phy_engine/model/models/digital/combinational/d_latch.h>
#include <phy_engine/model/models/digital/combinational/full_adder.h>
#include <phy_engine/model/models/digital/combinational/half_adder.h>
#include <phy_engine/model/models/digital/combinational/half_subtractor.h>
#include <phy_engine/model/models/digital/combinational/full_subtractor.h>
#include <phy_engine/model/models/digital/combinational/jk_ff.h>
#include <phy_engine/model/models/digital/logical/and.h>
#include <phy_engine/model/models/digital/logical/implication.h>
#include <phy_engine/model/models/digital/logical/input.h>
#include <phy_engine/model/models/digital/logical/nand.h>
#include <phy_engine/model/models/digital/logical/non_implication.h>
#include <phy_engine/model/models/digital/logical/nor.h>
#include <phy_engine/model/models/digital/logical/not.h>
#include <phy_engine/model/models/digital/logical/or.h>
#include <phy_engine/model/models/digital/logical/tri_state.h>
#include <phy_engine/model/models/digital/logical/xnor.h>
#include <phy_engine/model/models/digital/logical/xor.h>
#include <phy_engine/model/models/digital/logical/yes.h>

#include <algorithm>
#include <array>
#include <initializer_list>
#include <optional>
#include <stdexcept>
#include <unordered_map>
#include <utility>

namespace
{
using json = nlohmann::ordered_json;
using node = phy_engine::model::node_t;
using logic = phy_engine::model::digital_node_statement_t;

logic logic_value(char bit)
{
    switch(bit)
    {
        case '0': return logic::false_state;
        case '1': return logic::true_state;
        case 'x': case 'X': return logic::indeterminate_state;
        case 'z': case 'Z': return logic::high_impedence_state;
        default: throw std::runtime_error("Yosys JSON: invalid constant bit");
    }
}

std::string bit_name(std::string const& base, std::int64_t index, std::size_t width)
{
    return width == 1 ? base : base + "[" + std::to_string(index) + "]";
}

struct gate_key
{
    enum class kind { invert, and_gate, or_gate, nimp_gate } type{};
    node* a{};
    node* b{};
    bool operator==(gate_key const&) const = default;
};

struct gate_hash
{
    std::size_t operator()(gate_key const& key) const noexcept
    {
        auto h = reinterpret_cast<std::uintptr_t>(key.a);
        h ^= reinterpret_cast<std::uintptr_t>(key.b) + 0x9e3779b97f4a7c15ull + (h << 6u) + (h >> 2u);
        return h ^ static_cast<std::size_t>(key.type);
    }
};

class importer
{
public:
    phy_engine::netlist::netlist& nl;
    yosys_netlist_result result{};
    std::unordered_map<std::uint64_t, node*> nodes{};
    std::array<node*, 4> constants{};
    std::unordered_map<gate_key, node*, gate_hash> generated{};
    std::unordered_map<node*, logic> initial_values{};
    std::unordered_map<std::uint64_t, std::string> drivers{};
    std::optional<phy_engine::phy_lab_wrapper::async_reset::builder> async_banks{};

    explicit importer(phy_engine::netlist::netlist& netlist) : nl(netlist) {}

    node* make_node() { return &phy_engine::netlist::create_node(nl); }

    template<class Model>
    phy_engine::model::model_base* add(Model device, std::initializer_list<node*> pins, std::string_view name = {})
    {
        auto [model, pos] = phy_engine::netlist::add_model(nl, std::move(device));
        (void)pos;
        if(model == nullptr || model->ptr == nullptr) { throw std::runtime_error("Yosys import: model allocation failed"); }
        if(!name.empty())
        {
            model->name = fast_io::u8string{fast_io::u8string_view{reinterpret_cast<char8_t const*>(name.data()), name.size()}};
        }
        std::size_t pin{};
        for(auto* n: pins)
        {
            if(n == nullptr || !phy_engine::netlist::add_to_node(nl, *model, pin++, *n))
            {
                throw std::runtime_error("Yosys import: cannot connect model pin");
            }
        }
        ++result.models;
        return model;
    }

    node* constant(logic value)
    {
        auto const index = static_cast<std::size_t>(value);
        if(constants[index] == nullptr)
        {
            constants[index] = make_node();
            add(phy_engine::model::INPUT{.outputA = value}, {constants[index]});
        }
        return constants[index];
    }

    node* bit(json const& value)
    {
        if(value.is_number_integer())
        {
            if(value.is_number_unsigned() || value.get<std::int64_t>() >= 0)
            {
                auto const id = value.get<std::uint64_t>();
                auto [it, inserted] = nodes.try_emplace(id, nullptr);
                if(inserted) { it->second = make_node(); }
                return it->second;
            }
        }
        if(value.is_string())
        {
            auto const text = value.get<std::string>();
            if(text.size() == 1) { return constant(logic_value(text[0])); }
        }
        throw std::runtime_error("Yosys JSON: expected a nonnegative net ID or one constant bit");
    }

    node* output(json const& value, std::string const& cell_name)
    {
        // A constant connection on an unused cell output does not drive the shared constant net.
        if(value.is_string()) { (void)bit(value); return make_node(); }
        auto* n = bit(value);
        auto const id = value.get<std::uint64_t>();
        if(!drivers.emplace(id, cell_name).second)
        {
            throw std::runtime_error("Yosys JSON: multiple cell drivers for net " + std::to_string(id));
        }
        return n;
    }

    node* scalar(json const& cell, char const* port)
    {
        auto const& bits = cell.at("connections").at(port);
        if(!bits.is_array() || bits.size() != 1) { throw std::runtime_error("Yosys JSON: expected scalar port " + std::string(port)); }
        return bit(bits[0]);
    }

    node* scalar_output(json const& cell, char const* port, std::string const& name)
    {
        auto const& bits = cell.at("connections").at(port);
        if(!bits.is_array() || bits.size() != 1) { throw std::runtime_error("Yosys JSON: expected scalar output " + std::string(port)); }
        return output(bits[0], name);
    }

    gate_key key_for(gate_key::kind kind, node* a, node* b = nullptr) const
    {
        if((kind == gate_key::kind::and_gate || kind == gate_key::kind::or_gate) &&
           reinterpret_cast<std::uintptr_t>(a) > reinterpret_cast<std::uintptr_t>(b)) { std::swap(a, b); }
        return {kind,a,b};
    }

    void seed_explicit_gate(json const& cell)
    {
        auto const type=cell.value("type","");
        gate_key::kind kind{};
        if(type=="$_NOT_") { kind=gate_key::kind::invert; }
        else if(type=="$_AND_") { kind=gate_key::kind::and_gate; }
        else if(type=="$_OR_") { kind=gate_key::kind::or_gate; }
        else if(type=="$_ANDNOT_") { kind=gate_key::kind::nimp_gate; }
        else { return; }
        auto const& connections=cell.at("connections");
        if(!connections.contains("Y")) { return; }
        auto const& output=connections.at("Y");
        if(!output.is_array() || output.size()!=1 || !output[0].is_number_integer()) { return; }
        if(!output[0].is_number_unsigned() && output[0].get<std::int64_t>()<0) { return; }
        auto* a=scalar(cell,"A");
        auto* b=kind==gate_key::kind::invert ? nullptr : scalar(cell,"B");
        // Reuse only an exact existing primitive. Explicit cells still retain
        // their own outputs and normal driver validation in the import pass.
        generated.try_emplace(key_for(kind,a,b),bit(output[0]));
    }

    node* gate(gate_key::kind kind, node* a, node* b = nullptr)
    {
        auto const key=key_for(kind,a,b);
        if(auto it = generated.find(key); it != generated.end()) { return it->second; }
        auto* y = make_node();
        switch(kind)
        {
            case gate_key::kind::invert: add(phy_engine::model::NOT{}, {a, y}); break;
            case gate_key::kind::and_gate: add(phy_engine::model::AND{}, {a, b, y}); break;
            case gate_key::kind::or_gate: add(phy_engine::model::OR{}, {a, b, y}); break;
            case gate_key::kind::nimp_gate: add(phy_engine::model::NIMP{}, {a, b, y}); break;
        }
        generated.emplace(key, y);
        return y;
    }

    node* mux(node* a, node* b, node* select)
    {
        if(a == b) { return a; }
        if(select == constants[0]) { return a; }
        if(select == constants[1]) { return b; }
        // PhysicsLab has NIMP but no mux device: use three elements and share common subgates.
        return gate(gate_key::kind::or_gate,
                    gate(gate_key::kind::nimp_gate, a, select),
                    gate(gate_key::kind::and_gate, b, select));
    }

    node* positive(node* value, char polarity)
    {
        if(polarity == 'P') { return value; }
        if(polarity == 'N') { return gate(gate_key::kind::invert, value); }
        throw std::runtime_error("Yosys JSON: invalid clock/control polarity");
    }

    void sequential(json const& cell, std::string const& name, std::string const& family, std::string const& code)
    {
        auto* d = scalar(cell, "D");
        auto* q = scalar_output(cell, "Q", name);
        auto const initial = initial_values.contains(q) ? initial_values.at(q) : logic::false_state;
        if(initial == logic::true_state)
        {
            result.warnings.push_back("PhysicsLab cannot encode initial Q=1; provide a clocked reset before use: " + name);
        }
        if(family == "DLATCH" && code.size() == 1)
        {
            add(phy_engine::model::DLATCH{.q = initial}, {d, positive(scalar(cell, "E"), code[0]), q}, name);
            result.warnings.push_back("PhysicsLab export cannot preserve level-sensitive latch semantics: " + name);
            return;
        }
        if(code.empty()) { throw std::runtime_error("Yosys JSON: invalid sequential cell " + name); }
        auto* clock = positive(scalar(cell, "C"), code[0]);
        bool const asynchronous = (family == "DFF" && code.size() == 3) || (family == "DFFE" && code.size() == 4);
        bool const synchronous = family == "SDFF" || family == "SDFFE" || family == "SDFFCE";
        bool const enabled = family == "DFFE" || family == "SDFFE" || family == "SDFFCE";
        if(family != "DFF" && family != "DFFE" && !synchronous)
        {
            throw std::runtime_error("Yosys JSON: unsupported sequential cell " + name);
        }
        auto const expected = enabled ? (asynchronous || synchronous ? 4u : 2u) : (asynchronous || synchronous ? 3u : 1u);
        if(code.size() != expected) { throw std::runtime_error("Yosys JSON: invalid sequential cell " + name); }
        node* enable{};
        if(enabled)
        {
            enable = positive(scalar(cell, "E"), code.back());
        }
        node* reset{};
        logic reset_value{};
        if(asynchronous || synchronous)
        {
            if(code.size() < 3 || (code[1] != 'P' && code[1] != 'N') || (code[2] != '0' && code[2] != '1'))
            { throw std::runtime_error("Yosys JSON: invalid reset cell " + name); }
            reset_value = logic_value(code[2]);
            if(asynchronous)
            {
                if(!async_banks) { async_banks.emplace(nl, constant(logic::true_state)); }
                auto const before = async_banks->model_count_added();
                auto* valid = async_banks->validity(clock, scalar(cell, "R"), code[1] == 'P');
                result.models += async_banks->model_count_added() - before;
                auto* stored = make_node();
                // On a disabled first edge after reset, sample the visible
                // reset value rather than reviving the hidden pre-reset state.
                if(enabled) { d = mux(q, d, enable); }
                add(phy_engine::model::DFF{.q = initial}, {d, clock, stored}, name);
                if(reset_value == logic::false_state)
                { add(phy_engine::model::AND{}, {valid, stored, q}, name); }
                else
                { add(phy_engine::model::IMP{}, {valid, stored, q}, name); }
                return;
            }
            reset = positive(scalar(cell, "R"), code[1]);
        }
        if(enabled)
        {
            node* j{};
            node* k{};
            if(reset != nullptr)
            {
                // Share the control terms across the register bank. SDFFE
                // permits reset to update a disabled bit; SDFFCE holds it.
                auto* active = family == "SDFFCE" ? enable : gate(gate_key::kind::or_gate, reset, enable);
                auto* data_enable = gate(gate_key::kind::nimp_gate, enable, reset);
                if(reset_value == logic::false_state)
                {
                    j = gate(gate_key::kind::and_gate, data_enable, d);
                    k = gate(gate_key::kind::nimp_gate, active, j);
                }
                else
                {
                    k = gate(gate_key::kind::nimp_gate, data_enable, d);
                    j = gate(gate_key::kind::nimp_gate, active, k);
                }
            }
            else
            {
                j = gate(gate_key::kind::and_gate, enable, d);
                k = gate(gate_key::kind::nimp_gate, enable, d);
            }
            // Every bit uses one JK cell and two data-dependent gates.
            add(phy_engine::model::JKFF{.q = initial}, {j, k, clock, q}, name);
            return;
        }
        if(reset != nullptr)
        {
            d = reset_value == logic::false_state ? gate(gate_key::kind::nimp_gate, d, reset) : gate(gate_key::kind::or_gate, d, reset);
        }
        // The event scheduler samples every FF on a shared clock before it
        // commits Q updates, including direct Q-to-D register transfers.
        add(phy_engine::model::DFF{.q = initial}, {d, clock, q}, name);
    }

    void cell(json const& value, std::string const& name)
    {
        auto const type = value.at("type").get<std::string>();
        // flatten's hierarchy metadata is not a circuit cell and has no pins.
        if(type == "$scopeinfo") { return; }
        if(type == "PE_HALF_SUBTRACTOR" || type == "PE_FULL_SUBTRACTOR")
        {
            auto const& connections=value.at("connections");
            bool const full=type=="PE_FULL_SUBTRACTOR";
            auto const& a=connections.at("A"); auto const& b=connections.at("B");
            auto const* borrow_in=full ? &connections.at("BI") : nullptr;
            auto const* difference=connections.contains("Y") ? &connections.at("Y") : nullptr;
            auto const* borrow=connections.contains("BO") ? &connections.at("BO") : nullptr;
            if(a.size()!=b.size() || (borrow_in && borrow_in->size()!=a.size()) ||
               (difference && difference->size()!=a.size()) || (borrow && borrow->size()!=a.size()))
            { throw std::runtime_error("Yosys JSON: mismatched subtractor widths"); }
            for(std::size_t i{};i<a.size();++i)
            {
                auto* diff=difference ? output((*difference)[i],name) : make_node();
                auto* bo=borrow ? output((*borrow)[i],name) : make_node();
                if(full) { add(phy_engine::model::FULL_SUB{}, {bit(a[i]),bit(b[i]),bit((*borrow_in)[i]),diff,bo},name); }
                else { add(phy_engine::model::HALF_SUB{}, {bit(a[i]),bit(b[i]),diff,bo},name); }
            }
            return;
        }
        if(type == "PE_HALF_ADDER")
        {
            auto const& connections=value.at("connections");
            auto const& a=connections.at("A"); auto const& b=connections.at("B");
            auto const* sum=connections.contains("Y") ? &connections.at("Y") : nullptr;
            auto const* carry=connections.contains("CO") ? &connections.at("CO") : nullptr;
            if(a.size()!=b.size() || (sum && sum->size()!=a.size()) || (carry && carry->size()!=a.size()))
            { throw std::runtime_error("Yosys JSON: mismatched half-adder widths"); }
            for(std::size_t i{}; i<a.size(); ++i)
            {
                add(phy_engine::model::HALF_ADDER{}, {bit(a[i]),bit(b[i]),
                    sum ? output((*sum)[i],name) : make_node(), carry ? output((*carry)[i],name) : make_node()}, name);
            }
            return;
        }
        if(type == "$fa" || type == "PHY_FULL_ADDER" || type == "PE_FULL_ADDER")
        {
            auto const& connections = value.at("connections");
            auto const& a = connections.at("A");
            auto const& b = connections.at("B");
            auto const& c = connections.at(type == "PE_FULL_ADDER" ? "CI" : "C");
            auto const carry_port = type == "PE_FULL_ADDER" ? "CO" : "X";
            // opt_clean removes an unobserved black-box output connection. Keep the
            // physical adder and give each omitted output its own unconnected node.
            auto const* carry = connections.contains(carry_port) ? &connections.at(carry_port) : nullptr;
            auto const* sum = connections.contains("Y") ? &connections.at("Y") : nullptr;
            if(a.size() != b.size() || a.size() != c.size() ||
               (carry != nullptr && a.size() != carry->size()) || (sum != nullptr && a.size() != sum->size()))
            {
                throw std::runtime_error("Yosys JSON: mismatched full-adder widths");
            }
            for(std::size_t i{}; i < a.size(); ++i)
            {
                add(phy_engine::model::FULL_ADDER{}, {bit(a[i]), bit(b[i]), bit(c[i]),
                    sum != nullptr ? output((*sum)[i], name) : make_node(),
                    carry != nullptr ? output((*carry)[i], name) : make_node()}, name);
            }
            return;
        }
        if(type.size() >= 5 && type.starts_with("$_") && type.back() == '_')
        {
            auto const inner = type.substr(2, type.size() - 3);
            auto const separator = inner.find('_');
            if(separator != std::string::npos)
            {
                auto const family = inner.substr(0, separator);
                if(family == "DFF" || family == "DFFE" || family == "SDFF" || family == "SDFFE" || family == "SDFFCE" || family == "DLATCH")
                {
                    sequential(value, name, family, inner.substr(separator + 1));
                    return;
                }
            }
        }
        auto* y = scalar_output(value, "Y", name);
        auto* a = scalar(value, "A");
        if(type == "$_NOT_") { add(phy_engine::model::NOT{}, {a, y}, name); return; }
        if(type == "$_BUF_") { add(phy_engine::model::YES{}, {a, y}, name); return; }
        if(type == "$_TBUF_") { add(phy_engine::model::TRI{}, {a, scalar(value, "E"), y}, name); return; }
        auto* b = scalar(value, "B");
        if(type == "$_AND_") { add(phy_engine::model::AND{}, {a, b, y}, name); }
        else if(type == "$_OR_") { add(phy_engine::model::OR{}, {a, b, y}, name); }
        else if(type == "$_XOR_") { add(phy_engine::model::XOR{}, {a, b, y}, name); }
        else if(type == "$_XNOR_") { add(phy_engine::model::XNOR{}, {a, b, y}, name); }
        else if(type == "$_NAND_") { add(phy_engine::model::NAND{}, {a, b, y}, name); }
        else if(type == "$_NOR_") { add(phy_engine::model::NOR{}, {a, b, y}, name); }
        else if(type == "$_ANDNOT_") { add(phy_engine::model::NIMP{}, {a, b, y}, name); }
        else if(type == "$_ORNOT_") { add(phy_engine::model::IMP{}, {b, a, y}, name); }
        else if(type == "$_MUX_" || type == "$_NMUX_")
        {
            auto* select = scalar(value, "S");
            if(a == b || select == constants[0] || select == constants[1])
            {
                auto* selected = mux(a, b, select);
                if(type == "$_NMUX_") { add(phy_engine::model::NOT{}, {selected, y}, name); }
                else { add(phy_engine::model::YES{}, {selected, y}, name); }
            }
            else
            {
                auto* low = gate(gate_key::kind::nimp_gate, a, select);
                auto* high = gate(gate_key::kind::and_gate, b, select);
                if(type == "$_NMUX_") { add(phy_engine::model::NOR{}, {low, high, y}, name); }
                else { add(phy_engine::model::OR{}, {low, high, y}, name); }
            }
        }
        else if(type == "$_AOI3_" || type == "$_OAI3_" || type == "$_AOI4_" || type == "$_OAI4_")
        {
            auto const and_or = type.starts_with("$_AOI");
            auto const first_kind = and_or ? gate_key::kind::and_gate : gate_key::kind::or_gate;
            auto* first = gate(first_kind, a, b);
            auto* c = scalar(value, "C");
            if(type == "$_AOI4_" || type == "$_OAI4_") { c = gate(first_kind, c, scalar(value, "D")); }
            if(and_or) { add(phy_engine::model::NOR{}, {first, c, y}, name); }
            else { add(phy_engine::model::NAND{}, {first, c, y}, name); }
        }
        else { throw std::runtime_error("Yosys JSON: unsupported cell type " + type + " (" + name + ")"); }
    }

};
} // namespace

yosys_netlist_result import_yosys_netlist(phy_engine::netlist::netlist& netlist, std::string_view text, std::string_view top)
{
    auto const document = json::parse(text.begin(), text.end());
    auto const& modules = document.at("modules");
    std::string top_name{top};
    if(top_name.empty())
    {
        for(auto const& [name, module]: modules.items())
        {
            if(module.contains("attributes") && module["attributes"].contains("top"))
            {
                auto const& value = module["attributes"]["top"];
                if((value.is_string() && value.get<std::string>().find('1') != std::string::npos) || (value.is_number_integer() && value.get<int>() != 0))
                {
                    if(!top_name.empty()) { throw std::runtime_error("Yosys JSON: more than one top module"); }
                    top_name = name;
                }
            }
        }
        if(top_name.empty() && modules.size() == 1) { top_name = modules.begin().key(); }
    }
    if(top_name.empty() || !modules.contains(top_name)) { throw std::runtime_error("Yosys JSON: top module not found"); }
    auto const& module = modules.at(top_name);
    importer import{netlist};
    import.result.top = top_name;
    for(auto const& [name, port]: module.at("ports").items())
    {
        auto const direction = port.at("direction").get<std::string>();
        yosys_port_direction dir{};
        if(direction == "input") { dir = yosys_port_direction::input; }
        else if(direction == "output") { dir = yosys_port_direction::output; }
        else if(direction == "inout") { dir = yosys_port_direction::inout; }
        else { throw std::runtime_error("Yosys JSON: invalid port direction"); }
        auto const& bits = port.at("bits");
        auto const offset = port.value("offset", std::int64_t{});
        bool const upto = port.value("upto", 0) != 0;
        for(std::size_t bit{}; bit < bits.size(); ++bit)
        {
            auto const index = offset + static_cast<std::int64_t>(upto ? bits.size() - 1 - bit : bit);
            import.result.ports.push_back(yosys_port_bit{bit_name(name, index, bits.size()), name, dir, index, bits.size(), import.bit(bits[bit])});
        }
    }
    if(module.contains("netnames"))
    {
        for(auto const& [name, net]: module["netnames"].items())
        {
            (void)name;
            if(!net.contains("attributes") || !net["attributes"].contains("init") || !net["attributes"]["init"].is_string()) { continue; }
            auto const initial = net["attributes"]["init"].get<std::string>();
            auto const& bits = net.at("bits");
            for(std::size_t bit{}; bit < bits.size() && bit < initial.size(); ++bit)
            {
                import.initial_values[import.bit(bits[bit])] = logic_value(initial[initial.size() - 1 - bit]);
            }
        }
    }
    auto const& cells = module.at("cells");
    for(auto const& [name, cell]: cells.items())
    {
        try { import.seed_explicit_gate(cell); }
        catch(std::exception const& error)
        { throw std::runtime_error("Yosys import cell " + name + " (" + cell.value("type", "unknown") + "): " + error.what()); }
    }
    import.result.cells = 0;
    for(auto const& [name, cell]: cells.items())
    {
        if(cell.value("type", "") != "$scopeinfo") { ++import.result.cells; }
        try { import.cell(cell, name); }
        catch(std::exception const& error)
        {
            throw std::runtime_error("Yosys import cell " + name + " (" + cell.value("type", "unknown") + "): " + error.what());
        }
    }
    return std::move(import.result);
}
