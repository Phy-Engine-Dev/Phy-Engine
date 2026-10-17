#include <cstddef>
#include <cstdio>
#include <string>
#include <vector>

#include <phy_engine/phy_engine.h>
#include <phy_engine/verilog/digital/digital.h>
#include <phy_engine/verilog/digital/pe_synth.h>

namespace
{
using state = ::phy_engine::model::digital_node_statement_t;
using u8sv = ::fast_io::u8string_view;

u8sv view(::std::string const& text) noexcept
{
    return u8sv{reinterpret_cast<char8_t const*>(text.data()), text.size()};
}

::phy_engine::model::variant dv(state value) noexcept
{
    ::phy_engine::model::variant result{};
    result.type = ::phy_engine::model::variant_type::digital;
    result.digital = value;
    return result;
}

struct fixture
{
    struct port
    {
        ::fast_io::u8string name{};
        ::phy_engine::model::node_t* node{};
        ::phy_engine::model::model_base* input{};
    };
    ::phy_engine::circult circuit{};
    ::std::vector<port> ports{};

    bool build(::std::string const& source)
    {
        using namespace ::phy_engine::verilog::digital;
        circuit.set_analyze_type(::phy_engine::analyze_type::TR);
        circuit.get_analyze_setting().tr.t_step = 1e-9;
        circuit.get_analyze_setting().tr.t_stop = 1e-9;
        auto& nl = circuit.get_netlist();
        auto compiled = compile(view(source));
        if(!compiled.errors.empty() || compiled.modules.empty()) { return false; }
        auto design = build_design(::std::move(compiled));
        auto const* module = find_module(design, u8"top");
        if(module == nullptr) { return false; }
        auto instance = elaborate(design, *module);
        if(instance.mod == nullptr) { return false; }
        ::std::vector<::phy_engine::model::node_t*> nodes{};
        for(::std::size_t i{}; i < instance.mod->ports.size(); ++i)
        {
            auto const& p = instance.mod->ports.index_unchecked(i);
            auto& node = ::phy_engine::netlist::create_node(nl);
            nodes.push_back(__builtin_addressof(node));
            ::phy_engine::model::model_base* external{};
            if(p.dir == port_dir::input)
            {
                external = ::phy_engine::netlist::add_model(nl, ::phy_engine::model::INPUT{.outputA = state::false_state}).mod;
            }
            else if(p.dir == port_dir::output)
            {
                external = ::phy_engine::netlist::add_model(nl, ::phy_engine::model::OUTPUT{}).mod;
            }
            else { return false; }
            if(external == nullptr || external->ptr == nullptr) { return false; }
            external->name = p.name;
            if(!::phy_engine::netlist::add_to_node(nl, *external, 0, node)) { return false; }
            ports.push_back({p.name, __builtin_addressof(node), p.dir == port_dir::input ? external : nullptr});
        }
        // Sparse case writeback is enabled at O1; retain full four-valued selector matching.
        pe_synth_options options{};
        options.opt_level = 1;
        pe_synth_error error{};
        return synthesize_to_pe_netlist(nl, instance, nodes, &error, options);
    }

    port* find(::std::string const& name) noexcept
    {
        for(auto& p : ports) { if(p.name == view(name)) { return __builtin_addressof(p); } }
        return nullptr;
    }

    bool set(::std::string const& name, state value) noexcept
    {
        auto* p = find(name);
        return p != nullptr && p->input != nullptr && p->input->ptr->set_attribute(0, dv(value));
    }

    bool set_bus(char const* name, unsigned value, unsigned width = 3)
    {
        for(unsigned bit{}; bit < width; ++bit)
        {
            if(!set(::std::string{name} + "[" + ::std::to_string(bit) + "]",
                    (value & (1u << bit)) ? state::true_state : state::false_state)) { return false; }
        }
        return true;
    }

    bool expect(char const* name, unsigned value, unsigned width = 3)
    {
        for(unsigned bit{}; bit < width; ++bit)
        {
            auto* p = find(::std::string{name} + "[" + ::std::to_string(bit) + "]");
            auto const wanted = (value & (1u << bit)) ? state::true_state : state::false_state;
            if(p == nullptr || p->node->node_information.dn.state != wanted)
            {
                ::std::fprintf(stderr, "sparse case mismatch: %s[%u], expected bus=%u\n", name, bit, value);
                return false;
            }
        }
        return true;
    }

    void settle() noexcept
    {
        for(unsigned i{}; i < 4; ++i) { circuit.digital_clk(); }
    }

    ::std::size_t models() noexcept
    {
        ::std::size_t result{};
        for(auto const& block : circuit.get_netlist().models)
        {
            for(auto const* model = block.begin; model != block.curr; ++model)
            {
                if(model->type == ::phy_engine::model::model_type::normal && model->ptr != nullptr) { ++result; }
            }
        }
        return result;
    }
};

::std::string count_source(unsigned destinations, bool ff, bool with_default)
{
    ::std::string source = "module top(input [3:0] selector, input [7:0] data";
    if(ff) { source += ", input clk"; }
    for(unsigned i{}; i < destinations; ++i) { source += ", output reg [7:0] y" + ::std::to_string(i); }
    source += "); ";
    source += ff ? "always_ff @(posedge clk) begin " : "always @* begin ";
    source += "case (selector) ";
    for(unsigned i{}; i < destinations; ++i)
    {
        source += "4'd" + ::std::to_string(i) + ": y" + ::std::to_string(i) + (ff ? " <= data; " : " = data; ");
    }
    if(with_default)
    {
        source += "default: begin ";
        for(unsigned i{}; i < destinations; ++i)
        {
            source += "y" + ::std::to_string(i) + (ff ? " <= 8'd0; " : " = 8'd0; ");
        }
        source += "end ";
    }
    source += "endcase end endmodule";
    return source;
}

bool check_counts()
{
    for(bool ff : {false, true})
    {
        for(bool with_default : {false, true})
        {
            fixture small{}, large{};
            if(!small.build(count_source(4, ff, with_default)) || !large.build(count_source(16, ff, with_default))) { return false; }
            auto const small_count = small.models();
            auto const large_count = large.models();
            ::std::fprintf(stderr, "sparse case models: ff=%u default=%u destinations4=%zu destinations16=%zu\n",
                           unsigned(ff), unsigned(with_default), small_count, large_count);
            // Four times as many independently written buses must not create sixteen times as many muxes.
            if(large_count > 5 * small_count)
            {
                ::std::fprintf(stderr, "quadratic sparse case writeback remains\n");
                return false;
            }
        }
    }
    return true;
}

bool check_assigned_and_default()
{
    fixture f{};
    if(!f.build(R"(
module top(input [1:0] selector, input [2:0] data, output reg [2:0] left, output reg [2:0] right);
  always_comb begin
    left = 3'd5;
    right = 3'd6;
    case (selector)
      2'd0: left = data;
      2'd1: right = data;
      default: begin left = 3'd1; right = 3'd2; end
    endcase
  end
endmodule
)") || !f.circuit.analyze()) { return false; }
    for(unsigned selector{}; selector < 4; ++selector)
    {
        for(unsigned data{}; data < 8; ++data)
        {
            if(!f.set_bus("selector", selector, 2) || !f.set_bus("data", data)) { return false; }
            f.settle();
            if(!f.expect("left", selector == 0 ? data : selector == 1 ? 5 : 1) ||
               !f.expect("right", selector == 1 ? data : selector == 0 ? 6 : 2)) { return false; }
        }
    }
    return true;
}

bool check_latches(bool with_default)
{
    fixture f{};
    ::std::string source = R"(
module top(input [1:0] selector, input [2:0] data, output reg [2:0] left, output reg [2:0] right);
  always @* begin
    case (selector)
      2'd0: left = data;
      2'd1: right = data;
)";
    if(with_default) { source += "default: begin left = 3'd1; right = 3'd2; end "; }
    source += "endcase end endmodule";
    if(!f.build(source) || !f.circuit.analyze()) { return false; }
    // Initialize each latch via its own sparse branch.
    if(!f.set_bus("selector", 0, 2)) { return false; }
    f.settle();
    if(!f.set_bus("data", 3)) { return false; }
    f.settle();
    if(!f.set_bus("selector", 1, 2)) { return false; }
    f.settle();
    if(!f.set_bus("data", 4)) { return false; }
    f.settle();
    unsigned left{3}, right{4};
    for(unsigned data{}; data < 8; ++data)
    {
        for(unsigned selector{}; selector < 4; ++selector)
        {
            // Settle the decoded latch enables with data held before changing
            // data. Closing a transparent latch and changing data together
            // would violate the physical latch's setup/hold requirement.
            if(!f.set_bus("selector", selector, 2)) { return false; }
            f.settle();
            if(!f.set_bus("data", data)) { return false; }
            if(selector == 0) { left = data; }
            else if(selector == 1) { right = data; }
            else if(with_default) { left = 1; right = 2; }
            f.settle();
            if(!f.expect("left", left) || !f.expect("right", right)) { return false; }
        }
    }
    return true;
}

bool check_priority()
{
    fixture f{};
    if(!f.build(R"(
module top(input [1:0] selector, input [1:0] label0, input [1:0] label1, input [2:0] data,
           output reg [2:0] left, output reg [2:0] right, output reg [2:0] duplicate_left, output reg [2:0] duplicate_right);
  always_comb begin
    left = 3'd5; right = 3'd6;
    case (selector)
      label0: left = data;
      label1: right = data;
      default: begin left = 3'd1; right = 3'd2; end
    endcase
    duplicate_left = 3'd5; duplicate_right = 3'd6;
    case (selector)
      2'd0: duplicate_left = data;
      2'd0: duplicate_right = data;
      default: begin duplicate_left = 3'd1; duplicate_right = 3'd2; end
    endcase
  end
endmodule
)") || !f.circuit.analyze()) { return false; }
    for(unsigned l0{}; l0 < 4; ++l0)
    {
        for(unsigned l1{}; l1 < 4; ++l1)
        {
            for(unsigned selector{}; selector < 4; ++selector)
            {
                for(unsigned data{}; data < 8; ++data)
                {
                    if(!f.set_bus("label0", l0, 2) || !f.set_bus("label1", l1, 2) ||
                       !f.set_bus("selector", selector, 2) || !f.set_bus("data", data)) { return false; }
                    f.settle();
                    if(!f.expect("left", selector == l0 ? data : selector == l1 ? 5 : 1) ||
                       !f.expect("right", selector == l0 ? 6 : selector == l1 ? data : 2) ||
                       !f.expect("duplicate_left", selector == 0 ? data : 1) ||
                       !f.expect("duplicate_right", selector == 0 ? 6 : 2)) { return false; }
                }
            }
        }
    }
    return true;
}

bool check_wildcards(bool casex)
{
    fixture f{};
    ::std::string source = R"(
module top(input [1:0] selector, input [2:0] data, output reg [2:0] left, output reg [2:0] right);
  always_comb begin
    left = 3'd5; right = 3'd6;
)";
    source += casex ? "casex (selector) 2'b0x: left = data; 2'bx0: right = data; " :
                      "casez (selector) 2'b0z: left = data; 2'bz0: right = data; ";
    source += "default: begin left = 3'd1; right = 3'd2; end endcase end endmodule";
    if(!f.build(source) || !f.circuit.analyze()) { return false; }
    constexpr state states[]{state::false_state, state::true_state, state::indeterminate_state, state::high_impedence_state};
    auto matches_zero = [=](state s) noexcept
    {
        return s == state::false_state || s == state::high_impedence_state || (casex && s == state::indeterminate_state);
    };
    for(auto msb : states)
    {
        for(auto lsb : states)
        {
            for(unsigned data{}; data < 8; ++data)
            {
                if(!f.set("selector[1]", msb) || !f.set("selector[0]", lsb) || !f.set_bus("data", data)) { return false; }
                f.settle();
                auto const first = matches_zero(msb);
                auto const second = matches_zero(lsb);
                if(!f.expect("left", first ? data : second ? 5 : 1) ||
                   !f.expect("right", first ? 6 : second ? data : 2)) { return false; }
            }
        }
    }
    return true;
}

bool check_ff(bool with_default)
{
    fixture f{};
    ::std::string source = R"(
module top(input clk, input rst_n, input [1:0] selector, input [2:0] data, output reg [2:0] left, output reg [2:0] right);
  always_ff @(posedge clk or negedge rst_n) begin
    if(!rst_n) begin left <= 3'd0; right <= 3'd0; end
    else begin
      case (selector)
        2'd0: begin left <= data; right <= left; end
        2'd1: right <= data;
)";
    if(with_default) { source += "default: begin left <= right; right <= left; end "; }
    source += "endcase end end endmodule";
    if(!f.build(source) || !f.circuit.analyze()) { return false; }
    if(!f.set("clk", state::false_state) || !f.set("rst_n", state::false_state)) { return false; }
    f.settle();
    if(!f.expect("left", 0) || !f.expect("right", 0) || !f.set("rst_n", state::true_state)) { return false; }
    unsigned left{}, right{};
    for(unsigned data{}; data < 8; ++data)
    {
        for(unsigned selector{}; selector < 4; ++selector)
        {
            if(!f.set("clk", state::false_state)) { return false; }
            f.settle();
            if(!f.set_bus("selector", selector, 2) || !f.set_bus("data", data)) { return false; }
            f.settle();
            if(!f.expect("left", left) || !f.expect("right", right)) { return false; }
            auto const old_left = left;
            auto const old_right = right;
            if(selector == 0) { left = data; right = old_left; }
            else if(selector == 1) { right = data; }
            else if(with_default) { left = old_right; right = old_left; }
            if(!f.set("clk", state::true_state)) { return false; }
            f.settle();
            if(!f.expect("left", left) || !f.expect("right", right)) { return false; }
        }
    }
    return true;
}
}  // namespace

int main()
{
    if(!check_counts()) { return 1; }
    if(!check_assigned_and_default()) { return 2; }
    if(!check_latches(false) || !check_latches(true)) { return 3; }
    if(!check_priority()) { return 4; }
    if(!check_wildcards(false) || !check_wildcards(true)) { return 5; }
    if(!check_ff(false) || !check_ff(true)) { return 6; }
    return 0;
}
