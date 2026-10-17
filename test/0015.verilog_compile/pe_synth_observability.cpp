#include <cstddef>
#include <initializer_list>
#include <utility>

#include <phy_engine/phy_engine.h>
#include <phy_engine/model/models/digital/combinational/d_ff.h>
#include <phy_engine/model/models/digital/combinational/d_latch.h>
#include <phy_engine/model/models/digital/combinational/half_adder.h>
#include <phy_engine/model/models/digital/combinational/t_ff.h>
#include <phy_engine/model/models/digital/logical/input.h>
#include <phy_engine/model/models/digital/logical/output.h>
#include <phy_engine/model/models/digital/logical/tick_delay.h>
#include <phy_engine/model/models/digital/logical/yes.h>
#include <phy_engine/model/models/linear/resistance.h>
#include <phy_engine/verilog/digital/pe_synth_observability.h>

namespace
{
    using node = ::phy_engine::model::node_t;
    using netlist = ::phy_engine::netlist::netlist;

    node* make_node(netlist& nl) noexcept { return __builtin_addressof(::phy_engine::netlist::create_node(nl)); }

    template<typename Model>
    auto add(netlist& nl, Model model, ::std::initializer_list<node*> nodes) noexcept
    {
        auto const result = ::phy_engine::netlist::add_model(nl, ::std::move(model));
        ::std::size_t pin{};
        for(auto* n: nodes)
        {
            if(!::phy_engine::netlist::add_to_node(nl, *result.mod, pin++, *n)) { __builtin_trap(); }
        }
        return result;
    }

    bool prune(netlist& nl, ::std::vector<node*> const& ports = {}) noexcept
    { return ::phy_engine::verilog::digital::details::optimize_observable_models_in_pe_netlist(nl, ports); }

    auto count(netlist const& nl) noexcept { return ::phy_engine::netlist::get_num_of_model<true>(nl); }
}

int main()
{
    using namespace ::phy_engine::model;
    // One traversal removes a deep dead chain; named input ports remain.
    {
        netlist nl{};
        auto* head = make_node(nl);
        add(nl, INPUT{}, {head});
        for(unsigned i{}; i < 64; ++i)
        {
            auto* next = make_node(nl);
            add(nl, YES{}, {head, next});
            head = next;
        }
        auto named = add(nl, INPUT{}, {make_node(nl)});
        named.mod->name = ::fast_io::u8string{u8"unused_input_port"};
        if(!prune(nl) || count(nl) != 1 || prune(nl)) { return 1; }
    }
    // Unobservable feedback state is removable, even with no fanout-zero cell.
    {
        netlist nl{};
        auto* clock = make_node(nl);
        auto* state = make_node(nl);
        add(nl, INPUT{}, {clock});
        add(nl, DFF{}, {state, clock, state});
        if(!prune(nl) || count(nl) != 0) { return 2; }
    }
    // A sink or protected port keeps the same cycle, including its clock driver.
    for(bool sink: {false, true})
    {
        netlist nl{};
        auto* clock = make_node(nl);
        auto* state = make_node(nl);
        add(nl, INPUT{}, {clock});
        add(nl, DFF{}, {state, clock, state});
        if(sink) { add(nl, OUTPUT{}, {state}); }
        if(prune(nl, sink ? ::std::vector<node*>{} : ::std::vector<node*>{state}) || count(nl) != (sink ? 3u : 2u)) { return 3; }
    }
    // Any observed macro output retains the macro and both input drivers.
    {
        netlist nl{};
        auto* a = make_node(nl);
        auto* b = make_node(nl);
        auto* sum = make_node(nl);
        auto* carry = make_node(nl);
        add(nl, INPUT{}, {a});
        add(nl, INPUT{}, {b});
        add(nl, HALF_ADDER{}, {a, b, sum, carry});
        if(prune(nl, {carry}) || count(nl) != 3) { return 4; }
    }
    // Opaque digital models and analog consumers keep their entire input cones.
    for(bool analog: {false, true})
    {
        netlist nl{};
        auto* input = make_node(nl);
        auto* buffered = make_node(nl);
        auto* other = make_node(nl);
        add(nl, INPUT{}, {input});
        add(nl, YES{}, {input, buffered});
        if(analog) { add(nl, resistance{}, {buffered, other}); }
        else { add(nl, TFF{}, {buffered, buffered, other}); }
        if(prune(nl) || count(nl) != 3) { return 5; }
    }
    // Real TICK_DELAY output pin is 1; real DLATCH name is "DLATCH".
    {
        netlist nl{};
        auto* input = make_node(nl);
        auto* delayed = make_node(nl);
        auto* output = make_node(nl);
        add(nl, INPUT{}, {input});
        add(nl, TICK_DELAY{}, {input, delayed});
        add(nl, DLATCH{}, {delayed, input, output});
        if(prune(nl, {output}) || count(nl) != 3) { return 6; }
        if(!prune(nl) || count(nl) != 0) { return 7; }
    }
    // Preserve every driver of an observed multi-driver node.
    {
        netlist nl{};
        auto* output = make_node(nl);
        add(nl, INPUT{}, {output});
        add(nl, INPUT{}, {output});
        if(prune(nl, {output}) || count(nl) != 2) { return 8; }
    }
}
