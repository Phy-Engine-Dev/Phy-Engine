#include <phy_engine/phy_engine.h>
#include <phy_engine/model/models/digital/combinational/d_ff_arstn.h>

#include <array>
#include <iostream>
#include <stdexcept>
#include <utility>
#include <vector>

namespace
{
using node = phy_engine::model::node_t;
using logic = phy_engine::model::digital_node_statement_t;
using netlist = phy_engine::netlist::netlist;

template<typename Model>
void add(netlist& nl, Model device, std::initializer_list<node*> pins)
{
    auto* model = phy_engine::netlist::add_model(nl, std::move(device)).mod;
    std::size_t pin{};
    for(auto* target: pins)
    {
        if(!model || !phy_engine::netlist::add_to_node(nl, *model, pin++, *target))
        { throw std::runtime_error("cannot connect snapshot test model"); }
    }
}

void run(bool reverse, bool mixed)
{
    phy_engine::circult circuit{};
    circuit.set_analyze_type(phy_engine::analyze_type::TR);
    circuit.get_analyze_setting().tr.t_step = circuit.get_analyze_setting().tr.t_stop = 1e-9;
    auto& nl = circuit.get_netlist();
    auto* clock = &phy_engine::netlist::create_node(nl);
    auto* driver = phy_engine::netlist::add_model(nl, phy_engine::model::INPUT{.outputA=logic::false_state}).mod;
    if(!driver || !phy_engine::netlist::add_to_node(nl, *driver, 0, *clock))
    { throw std::runtime_error("cannot connect clock"); }
    constexpr unsigned count = 31;
    std::array<node*, count> states{};
    std::array<bool, count> expected{};
    for(unsigned i{}; i<count; ++i)
    {
        states[i] = &phy_engine::netlist::create_node(nl);
        expected[i] = (0x159af372u >> i) & 1u;
    }
    for(unsigned order{}; order<count; ++order)
    {
        auto const i = reverse ? count-1-order : order;
        auto* input = states[(i+1)%count];
        auto const initial = expected[i] ? logic::true_state : logic::false_state;
        if(mixed && (i&1u))
        {
            auto* complement = &phy_engine::netlist::create_node(nl);
            add(nl, phy_engine::model::NOT{}, {input, complement});
            add(nl, phy_engine::model::JKFF{.q=initial}, {input, complement, clock, states[i]});
        }
        else { add(nl, phy_engine::model::DFF{.q=initial}, {input, clock, states[i]}); }
    }
    if(!circuit.analyze()) { throw std::runtime_error("snapshot analysis failed"); }
    auto set_clock = [&](bool high) {
        phy_engine::model::variant value{};
        value.type = phy_engine::model::variant_type::digital;
        value.digital = high ? logic::true_state : logic::false_state;
        if(!driver->ptr->set_attribute(0, value)) { throw std::runtime_error("cannot drive clock"); }
        circuit.digital_clk();
    };
    auto check = [&]() {
        for(unsigned i{}; i<count; ++i)
        {
            if(states[i]->node_information.dn.state != (expected[i] ? logic::true_state : logic::false_state))
            { throw std::runtime_error("same-clock register chain observed a new Q value"); }
        }
    };
    set_clock(false); check();
    for(unsigned cycle{}; cycle<256; ++cycle)
    {
        auto const previous = expected;
        for(unsigned i{}; i<count; ++i) { expected[i] = previous[(i+1)%count]; }
        set_clock(true); check();
        set_clock(true); check(); // No additional edge.
        set_clock(false); check();
    }
}

enum class source_kind { toggle, toggle_low, asynchronous_dff, counter, random_generator };

void run_mixed_primitives(bool reverse, source_kind kind, bool reset_to_one = false)
{
    phy_engine::circult circuit{};
    circuit.set_analyze_type(phy_engine::analyze_type::TR);
    circuit.get_analyze_setting().tr.t_step = circuit.get_analyze_setting().tr.t_stop = 1e-9;
    auto& nl = circuit.get_netlist();
    auto make_node = [&] { return &phy_engine::netlist::create_node(nl); };
    auto input = [&](node* target, bool initial) {
        auto* model = phy_engine::netlist::add_model(nl, phy_engine::model::INPUT{.outputA=initial ? logic::true_state : logic::false_state}).mod;
        if(!model || !phy_engine::netlist::add_to_node(nl, *model, 0, *target)) { throw std::runtime_error("cannot connect mixed clock input"); }
        return model;
    };
    auto drive = [&](phy_engine::model::model_base* model, bool value) {
        phy_engine::model::variant attribute{};
        attribute.type = phy_engine::model::variant_type::digital;
        attribute.digital = value ? logic::true_state : logic::false_state;
        if(!model->ptr->set_attribute(0, attribute)) { throw std::runtime_error("cannot drive mixed snapshot input"); }
    };
    auto* clock = make_node(); auto* clock_input = input(clock, false);
    auto* one = make_node(); input(one, true);
    auto* zero = make_node(); input(zero, false);
    auto* data = make_node(); auto* data_input = input(data, false);
    auto* reset = make_node(); auto* reset_input = input(reset, true);
    std::array<node*, 4> source{};
    for(auto& state: source) { state = make_node(); }
    // One source feeds both sampled-data inputs and toggle/count controls.
    // Every consumer must use its pre-edge Q, regardless of insertion order.
    auto* q = source[3];
    std::array<node*, 5> sampled{};
    for(auto& state: sampled) { state = make_node(); }
    std::array<node*, 4> count{};
    for(auto& state: count) { state = make_node(); }
    auto add_source = [&] {
        switch(kind)
        {
            case source_kind::toggle: add(nl, phy_engine::model::TFF{}, {one,clock,q}); break;
            case source_kind::toggle_low: add(nl, phy_engine::model::T_BAR_FF{}, {zero,clock,q}); break;
            case source_kind::asynchronous_dff:
                add(nl, phy_engine::model::DFF_ARSTN{.reset_value=reset_to_one ? logic::true_state : logic::false_state}, {data,clock,reset,q}); break;
            case source_kind::counter: add(nl, phy_engine::model::COUNTER4{}, {source[0],source[1],source[2],q,clock,one}); break;
            case source_kind::random_generator: add(nl, phy_engine::model::RANDOM_GENERATOR4{.state=0u}, {source[0],source[1],source[2],q,clock,reset}); break;
        }
    };
    auto add_consumers = [&] {
        add(nl, phy_engine::model::DFF{}, {q,clock,sampled[0]});
        add(nl, phy_engine::model::JKFF{}, {q,q,clock,sampled[1]});
        add(nl, phy_engine::model::TFF{}, {q,clock,sampled[2]});
        add(nl, phy_engine::model::T_BAR_FF{}, {q,clock,sampled[3]});
        add(nl, phy_engine::model::DFF_ARSTN{}, {q,clock,one,sampled[4]});
        add(nl, phy_engine::model::COUNTER4{}, {count[0],count[1],count[2],count[3],clock,q});
    };
    if(reverse) { add_consumers(); add_source(); }
    else { add_source(); add_consumers(); }
    if(!circuit.analyze()) { throw std::runtime_error("mixed snapshot analysis failed"); }
    bool source_expected{};
    std::array<bool, 5> sampled_expected{};
    unsigned count_expected{}, source_count{}, random_phase{};
    // Public sequence for the generator's reset-to-zero, injected-bit LFSR.
    constexpr std::array<unsigned, 15> random_values{0,1,3,7,14,13,11,6,12,9,2,5,10,4,8};
    auto check = [&] {
        auto binary = [&](node* target, bool expected) {
            if(target->node_information.dn.state != (expected ? logic::true_state : logic::false_state))
            { throw std::runtime_error("mixed edge-triggered primitive observed a new same-clock Q"); }
        };
        binary(q, source_expected);
        for(unsigned i{}; i < sampled.size(); ++i) { binary(sampled[i], sampled_expected[i]); }
        for(unsigned i{}; i < count.size(); ++i) { binary(count[i], (count_expected >> (3u-i)) & 1u); }
        if(kind == source_kind::counter || kind == source_kind::random_generator)
        {
            auto const value = kind == source_kind::counter ? source_count : random_values[random_phase];
            for(unsigned i{}; i < source.size(); ++i) { binary(source[i], (value >> (3u-i)) & 1u); }
        }
    };
    circuit.digital_clk(); check();
    for(unsigned cycle{}; cycle < 256; ++cycle)
    {
        drive(clock_input, false); circuit.digital_clk(); check();
        if((kind == source_kind::asynchronous_dff || kind == source_kind::random_generator) && cycle % 17u == 11u)
        {
            // Reset at an idle clock must clear the source without clocking consumers.
            drive(reset_input, false); source_expected = reset_to_one; random_phase = 0;
            circuit.digital_clk(); check();
            drive(reset_input, true); circuit.digital_clk(); check();
        }
        bool const next_data = (cycle / 3u) % 2u == 0u;
        drive(data_input, next_data); circuit.digital_clk(); check();
        auto const old_source = source_expected;
        sampled_expected[0] = sampled_expected[4] = old_source;
        if(old_source) { sampled_expected[1] = !sampled_expected[1]; sampled_expected[2] = !sampled_expected[2]; count_expected = (count_expected+1u)&15u; }
        else { sampled_expected[3] = !sampled_expected[3]; }
        switch(kind)
        {
            case source_kind::toggle: case source_kind::toggle_low: source_expected = !source_expected; break;
            case source_kind::asynchronous_dff: source_expected = next_data; break;
            case source_kind::counter: source_count = (source_count+1u)&15u; source_expected = source_count&1u; break;
            case source_kind::random_generator: random_phase = (random_phase+1u)%random_values.size(); source_expected = random_values[random_phase]&1u; break;
        }
        drive(clock_input, true); circuit.digital_clk(); check();
        circuit.digital_clk(); check(); // The same high level must not clock twice.
    }
}
}

int main()
{
    try
    {
        for(bool reverse: {false, true}) for(bool mixed: {false, true}) { run(reverse, mixed); }
        for(bool reverse: {false, true})
        {
            for(auto kind: {source_kind::toggle, source_kind::toggle_low, source_kind::asynchronous_dff, source_kind::counter, source_kind::random_generator})
            { run_mixed_primitives(reverse, kind); }
            run_mixed_primitives(reverse, source_kind::asynchronous_dff, true);
        }
        std::cout << "Mixed edge-triggered digital snapshot regression passed\n";
    }
    catch(std::exception const& error) { std::cerr << error.what() << '\n'; return 1; }
}
