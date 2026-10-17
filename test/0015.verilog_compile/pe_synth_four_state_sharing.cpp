#include <cstddef>
#include <vector>

#include <phy_engine/phy_engine.h>
#include <phy_engine/verilog/digital/pe_synth.h>

namespace
{
using state = ::phy_engine::model::digital_node_statement_t;
using node = ::phy_engine::model::node_t;

::phy_engine::model::variant dv(state value) noexcept
{
    ::phy_engine::model::variant result{};
    result.type = ::phy_engine::model::variant_type::digital;
    result.digital = value;
    return result;
}
}

int main()
{
    using namespace ::phy_engine;
    circult circuit{};
    circuit.set_analyze_type(analyze_type::TR);
    circuit.get_analyze_setting().tr.t_step = 1e-9;
    circuit.get_analyze_setting().tr.t_stop = 1e-9;
    auto& nl = circuit.get_netlist();
    auto make_node = [&]() { return __builtin_addressof(netlist::create_node(nl)); };
    auto* a = make_node();
    auto* b = make_node();
    auto input_a = netlist::add_model(nl, model::INPUT{}).mod;
    auto input_b = netlist::add_model(nl, model::INPUT{}).mod;
    if(input_a == nullptr || input_b == nullptr) { return 1; }
    input_a->name = ::fast_io::u8string{u8"a"};
    input_b->name = ::fast_io::u8string{u8"b"};
    if(!netlist::add_to_node(nl, *input_a, 0, *a) || !netlist::add_to_node(nl, *input_b, 0, *b)) { return 2; }

    ::std::vector<::phy_engine::model::model_base*> outputs{};
    auto probe = [&](node* value) -> bool
    {
        auto* sink = netlist::add_model(nl, model::OUTPUT{}).mod;
        if(sink == nullptr || !netlist::add_to_node(nl, *sink, 0, *value)) { return false; }
        outputs.push_back(sink);
        return true;
    };
    for(unsigned reverse{}; reverse < 2; ++reverse)
    {
        auto* equality = netlist::add_model(nl, model::CASE_EQ{}).mod;
        auto* value = make_node();
        if(equality == nullptr || !netlist::add_to_node(nl, *equality, 0, *(reverse ? b : a)) ||
           !netlist::add_to_node(nl, *equality, 1, *(reverse ? a : b)) ||
           !netlist::add_to_node(nl, *equality, 2, *value) || !probe(value)) { return 3; }
    }
    for(unsigned copy{}; copy < 2; ++copy)
    {
        auto* unknown = netlist::add_model(nl, model::IS_UNKNOWN{}).mod;
        auto* value = make_node();
        if(unknown == nullptr || !netlist::add_to_node(nl, *unknown, 0, *a) ||
           !netlist::add_to_node(nl, *unknown, 1, *value) || !probe(value)) { return 4; }
    }
    // Same input does not make a NOT and IS_UNKNOWN interchangeable.
    auto* inverter = netlist::add_model(nl, model::NOT{}).mod;
    auto* inverse = make_node();
    if(inverter == nullptr || !netlist::add_to_node(nl, *inverter, 0, *a) ||
       !netlist::add_to_node(nl, *inverter, 1, *inverse) || !probe(inverse)) { return 5; }

    if(!verilog::digital::details::optimize_strash_in_pe_netlist(nl, {})) { return 6; }
    unsigned equalities{}, unknowns{}, inverters{};
    for(auto const& block: nl.models)
    {
        for(auto const* item = block.begin; item != block.curr; ++item)
        {
            if(item->type != model::model_type::normal || item->ptr == nullptr) { continue; }
            auto const name = item->ptr->get_model_name();
            equalities += name == u8"CASE_EQ";
            unknowns += name == u8"IS_UNKNOWN";
            inverters += name == u8"NOT";
        }
    }
    if(equalities != 1 || unknowns != 1 || inverters != 1 || !circuit.analyze()) { return 7; }

    constexpr state states[]{state::false_state, state::true_state, state::indeterminate_state, state::high_impedence_state};
    for(auto av: states)
    {
        for(auto bv: states)
        {
            if(!input_a->ptr->set_attribute(0, dv(av)) || !input_b->ptr->set_attribute(0, dv(bv))) { return 8; }
            for(unsigned tick{}; tick < 3; ++tick) { circuit.digital_clk(); }
            state const expected[]{av == bv ? state::true_state : state::false_state,
                                   av == bv ? state::true_state : state::false_state,
                                   verilog::digital::is_unknown(av) ? state::true_state : state::false_state,
                                   verilog::digital::is_unknown(av) ? state::true_state : state::false_state,
                                   verilog::digital::logic_not(av)};
            for(::std::size_t i{}; i < outputs.size(); ++i)
            {
                auto const pins = outputs[i]->ptr->generate_pin_view();
                if(pins.pins[0].nodes->node_information.dn.state != expected[i]) { return 9; }
            }
        }
    }
    return 0;
}
