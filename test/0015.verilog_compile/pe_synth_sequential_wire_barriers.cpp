#include <cstddef>
#include <cstdio>
#include <initializer_list>
#include <utility>
#include <vector>

#include <phy_engine/phy_engine.h>
#include <phy_engine/verilog/digital/pe_synth.h>

namespace
{
using node = ::phy_engine::model::node_t;
using netlist = ::phy_engine::netlist::netlist;
using state = ::phy_engine::model::digital_node_statement_t;

node* make_node(netlist& nl) noexcept { return __builtin_addressof(::phy_engine::netlist::create_node(nl)); }

template<typename Model>
::phy_engine::model::model_base* add(netlist& nl, Model model, ::std::initializer_list<node*> nodes) noexcept
{
    auto const result = ::phy_engine::netlist::add_model(nl, ::std::move(model));
    if(result.mod == nullptr) { return nullptr; }
    ::std::size_t pin{};
    for(auto* n : nodes)
    {
        if(!::phy_engine::netlist::add_to_node(nl, *result.mod, pin++, *n)) { return nullptr; }
    }
    return result.mod;
}

node* buffered(netlist& nl, node* input) noexcept
{
    auto* intermediate = make_node(nl);
    auto* output = make_node(nl);
    if(add(nl, ::phy_engine::model::YES{}, {input, intermediate}) == nullptr ||
       add(nl, ::phy_engine::model::YES{}, {intermediate, output}) == nullptr) { return nullptr; }
    return output;
}

::std::size_t buffers(netlist& nl) noexcept
{
    ::std::size_t count{};
    for(auto const& block : nl.models)
    {
        for(auto const* model = block.begin; model != block.curr; ++model)
        {
            if(model->type == ::phy_engine::model::model_type::normal && model->ptr != nullptr &&
               model->ptr->get_model_name() == u8"YES") { ++count; }
        }
    }
    return count;
}

::phy_engine::model::variant dv(state value) noexcept
{
    ::phy_engine::model::variant result{};
    result.type = ::phy_engine::model::variant_type::digital;
    result.digital = value;
    return result;
}

bool check_control_and_delay_barriers()
{
    netlist nl{};
    auto* input = make_node(nl);
    if(add(nl, ::phy_engine::model::INPUT{}, {input}) == nullptr) { return false; }
    auto* dff_data = buffered(nl, input);
    auto* dff_clock = buffered(nl, input);
    auto* arst_data = buffered(nl, input);
    auto* arst_clock = buffered(nl, input);
    auto* arst_reset = buffered(nl, input);
    auto* latch_data = buffered(nl, input);
    auto* latch_enable = buffered(nl, input);
    auto* delay_data = buffered(nl, input);
    if(dff_data == nullptr || dff_clock == nullptr || arst_data == nullptr || arst_clock == nullptr ||
       arst_reset == nullptr || latch_data == nullptr || latch_enable == nullptr || delay_data == nullptr) { return false; }
    auto* dff = add(nl, ::phy_engine::model::DFF{}, {dff_data, dff_clock, make_node(nl)});
    auto* arst = add(nl, ::phy_engine::model::DFF_ARSTN{}, {arst_data, arst_clock, arst_reset, make_node(nl)});
    auto* latch = add(nl, ::phy_engine::model::DLATCH{}, {latch_data, latch_enable, make_node(nl)});
    auto* delay = add(nl, ::phy_engine::model::TICK_DELAY{1}, {delay_data, make_node(nl)});
    if(dff == nullptr || arst == nullptr || latch == nullptr || delay == nullptr) { return false; }
    ::phy_engine::verilog::digital::details::optimize_eliminate_yes_buffers(nl, {});
    if(buffers(nl) != 16)
    {
        ::std::fprintf(stderr, "stateful sampling barriers lost: expected 16 buffers, got %zu\n", buffers(nl));
        return false;
    }
    auto const dff_pins = dff->ptr->generate_pin_view();
    auto const arst_pins = arst->ptr->generate_pin_view();
    auto const latch_pins = latch->ptr->generate_pin_view();
    auto const delay_pins = delay->ptr->generate_pin_view();
    return dff_pins.pins[0].nodes == dff_data && dff_pins.pins[1].nodes == dff_clock &&
           arst_pins.pins[0].nodes == arst_data && arst_pins.pins[1].nodes == arst_clock && arst_pins.pins[2].nodes == arst_reset &&
           latch_pins.pins[0].nodes == latch_data && latch_pins.pins[1].nodes == latch_enable && delay_pins.pins[0].nodes == delay_data;
}

bool check_old_values()
{
    ::phy_engine::circult circuit{};
    circuit.set_analyze_type(::phy_engine::analyze_type::TR);
    circuit.get_analyze_setting().tr.t_step = 1e-9;
    circuit.get_analyze_setting().tr.t_stop = 1e-9;
    auto& nl = circuit.get_netlist();
    auto* clock = make_node(nl);
    auto* left = make_node(nl);
    auto* right = make_node(nl);
    auto* clock_model = add(nl, ::phy_engine::model::INPUT{.outputA = state::false_state}, {clock});
    if(clock_model == nullptr) { return false; }
    clock_model->name = ::fast_io::u8string{u8"clk"};
    auto* old_left = buffered(nl, left);
    auto* old_right = buffered(nl, right);
    if(old_left == nullptr || old_right == nullptr) { return false; }
    if(add(nl, ::phy_engine::model::DFF{.q = state::false_state}, {old_right, clock, left}) == nullptr ||
       add(nl, ::phy_engine::model::DFF{.q = state::true_state}, {old_left, clock, right}) == nullptr) { return false; }
    ::phy_engine::verilog::digital::details::optimize_eliminate_yes_buffers(nl, {clock, left, right});
    if(buffers(nl) != 4 || !circuit.analyze()) { return false; }
    circuit.digital_clk();
    if(left->node_information.dn.state != state::false_state || right->node_information.dn.state != state::true_state) { return false; }
    for(unsigned cycle{}; cycle < 8; ++cycle)
    {
        if(!clock_model->ptr->set_attribute(0, dv(state::true_state))) { return false; }
        circuit.digital_clk();
        auto const left_expected = cycle % 2 == 0 ? state::true_state : state::false_state;
        auto const right_expected = cycle % 2 == 0 ? state::false_state : state::true_state;
        if(left->node_information.dn.state != left_expected || right->node_information.dn.state != right_expected)
        {
            ::std::fprintf(stderr, "same-clock register swap observed new values at cycle %u\n", cycle);
            return false;
        }
        if(!clock_model->ptr->set_attribute(0, dv(state::false_state))) { return false; }
        circuit.digital_clk();
    }
    return true;
}

bool check_combinational_collapse()
{
    netlist nl{};
    auto* input = make_node(nl);
    auto* output = buffered(nl, input);
    if(output == nullptr || add(nl, ::phy_engine::model::INPUT{}, {input}) == nullptr ||
       add(nl, ::phy_engine::model::OUTPUT{}, {output}) == nullptr) { return false; }
    ::phy_engine::verilog::digital::details::optimize_eliminate_yes_buffers(nl, {output});
    return buffers(nl) == 1;
}

bool check_verilog_internal_swap()
{
    using namespace ::phy_engine::verilog::digital;
    auto compiled = compile(u8R"(
module top(input clk, input rst_n, output left, output right);
  reg q, r;
  wire old_q, old_r;
  assign old_q = q;
  assign old_r = r;
  assign left = q;
  assign right = r;
  always_ff @(posedge clk or negedge rst_n) begin
    if(!rst_n) begin q <= 1'b0; r <= 1'b1; end
    else begin q <= old_r; r <= old_q; end
  end
endmodule
)");
    if(!compiled.errors.empty() || compiled.modules.empty()) { return false; }
    auto design = build_design(::std::move(compiled));
    auto const* module = find_module(design, u8"top");
    if(module == nullptr) { return false; }
    auto instance = elaborate(design, *module);
    if(instance.mod == nullptr) { return false; }
    ::phy_engine::circult circuit{};
    circuit.set_analyze_type(::phy_engine::analyze_type::TR);
    circuit.get_analyze_setting().tr.t_step = 1e-9;
    circuit.get_analyze_setting().tr.t_stop = 1e-9;
    auto& nl = circuit.get_netlist();
    ::std::vector<node*> ports{};
    ::phy_engine::model::model_base* clock{};
    ::phy_engine::model::model_base* reset{};
    node* left{};
    node* right{};
    for(::std::size_t i{}; i < instance.mod->ports.size(); ++i)
    {
        auto const& p = instance.mod->ports.index_unchecked(i);
        auto* n = make_node(nl);
        ports.push_back(n);
        if(p.name == u8"clk") { clock = add(nl, ::phy_engine::model::INPUT{.outputA = state::false_state}, {n}); }
        else if(p.name == u8"rst_n") { reset = add(nl, ::phy_engine::model::INPUT{.outputA = state::false_state}, {n}); }
        else if(p.name == u8"left") { left = n; }
        else if(p.name == u8"right") { right = n; }
    }
    if(clock == nullptr || reset == nullptr || left == nullptr || right == nullptr) { return false; }
    clock->name = ::fast_io::u8string{u8"clk"};
    reset->name = ::fast_io::u8string{u8"rst_n"};
    pe_synth_options options{};
    options.opt_level = 1;
    options.assume_binary_inputs = true;
    pe_synth_error error{};
    if(!synthesize_to_pe_netlist(nl, instance, ports, &error, options) || !circuit.analyze()) { return false; }
    circuit.digital_clk();
    if(left->node_information.dn.state != state::false_state || right->node_information.dn.state != state::true_state) { return false; }
    if(!reset->ptr->set_attribute(0, dv(state::true_state))) { return false; }
    circuit.digital_clk();
    for(unsigned cycle{}; cycle < 8; ++cycle)
    {
        if(!clock->ptr->set_attribute(0, dv(state::true_state))) { return false; }
        circuit.digital_clk();
        if(left->node_information.dn.state != (cycle % 2 == 0 ? state::true_state : state::false_state) ||
           right->node_information.dn.state != (cycle % 2 == 0 ? state::false_state : state::true_state))
        {
            ::std::fprintf(stderr, "optimized Verilog internal swap lost old values at cycle %u\n", cycle);
            return false;
        }
        if(!clock->ptr->set_attribute(0, dv(state::false_state))) { return false; }
        circuit.digital_clk();
    }
    return true;
}
}  // namespace

int main()
{
    if(!check_control_and_delay_barriers()) { return 1; }
    if(!check_old_values()) { return 2; }
    if(!check_combinational_collapse()) { return 3; }
    if(!check_verilog_internal_swap()) { return 4; }
    return 0;
}
