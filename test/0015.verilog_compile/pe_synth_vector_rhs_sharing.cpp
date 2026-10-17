#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <vector>

#include <phy_engine/phy_engine.h>
#include <phy_engine/verilog/digital/digital.h>
#include <phy_engine/verilog/digital/pe_synth.h>

namespace
{
using state = ::phy_engine::model::digital_node_statement_t;
using u8sv = ::fast_io::u8string_view;

::phy_engine::model::variant dv(state v) noexcept
{
    ::phy_engine::model::variant result{};
    result.digital = v;
    result.type = ::phy_engine::model::variant_type::digital;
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

    bool build(u8sv source, bool binary = false, bool adders = false)
    {
        using namespace ::phy_engine::verilog::digital;
        circuit.set_analyze_type(::phy_engine::analyze_type::TR);
        circuit.get_analyze_setting().tr.t_step = 1e-9;
        circuit.get_analyze_setting().tr.t_stop = 1e-9;
        auto& nl = circuit.get_netlist();
        auto compiled = compile(source);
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
            ports.push_back(port{p.name, __builtin_addressof(node), p.dir == port_dir::input ? external : nullptr});
        }
        // O0 exposes repeated expression construction directly: later optimization must not hide it.
        pe_synth_options options{};
        options.assume_binary_inputs = binary;
        options.optimize_adders = adders;
        options.opt_level = adders ? 1 : 0;
        pe_synth_error error{};
        return synthesize_to_pe_netlist(nl, instance, nodes, &error, options);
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

    ::std::size_t adder_macros() noexcept
    {
        ::std::size_t result{};
        for(auto const& block : circuit.get_netlist().models)
        {
            for(auto const* model = block.begin; model != block.curr; ++model)
            {
                if(model->type != ::phy_engine::model::model_type::normal || model->ptr == nullptr) { continue; }
                auto const name = model->ptr->get_model_name();
                if(name == u8"FULL_ADDER" || name == u8"HALF_ADDER") { ++result; }
            }
        }
        return result;
    }

    port* find(u8sv name) noexcept
    {
        for(auto& p : ports) { if(p.name == name) { return __builtin_addressof(p); } }
        return nullptr;
    }

    bool set(u8sv name, state value) noexcept
    {
        auto* p = find(name);
        return p != nullptr && p->input != nullptr && p->input->ptr->set_attribute(0, dv(value));
    }

    // Behavioral cases use three-bit buses; construct their scalar port names explicitly.
    bool set_bus(u8sv base, unsigned value) noexcept
    {
        for(unsigned bit{}; bit < 3; ++bit)
        {
            char8_t name[32]{};
            if(base.size() + 3 >= sizeof(name)) { return false; }
            for(::std::size_t i{}; i < base.size(); ++i) { name[i] = base[i]; }
            name[base.size()] = u8'[';
            name[base.size() + 1] = static_cast<char8_t>(u8'0' + bit);
            name[base.size() + 2] = u8']';
            if(!set(u8sv{name, base.size() + 3}, (value & (1u << bit)) ? state::true_state : state::false_state)) { return false; }
        }
        return true;
    }

    bool expect_bus(u8sv base, unsigned expected) noexcept
    {
        for(unsigned bit{}; bit < 3; ++bit)
        {
            char8_t name[32]{};
            if(base.size() + 3 >= sizeof(name)) { return false; }
            for(::std::size_t i{}; i < base.size(); ++i) { name[i] = base[i]; }
            name[base.size()] = u8'[';
            name[base.size() + 1] = static_cast<char8_t>(u8'0' + bit);
            name[base.size() + 2] = u8']';
            auto* p = find(u8sv{name, base.size() + 3});
            auto const value = (expected & (1u << bit)) ? state::true_state : state::false_state;
            if(p == nullptr || p->node->node_information.dn.state != value) { return false; }
        }
        return true;
    }

    void settle() noexcept
    {
        for(unsigned i{}; i < 4; ++i) { circuit.digital_clk(); }
    }
};

bool check_counts()
{
    ::std::size_t counts[2][3]{};
    constexpr unsigned widths[]{16, 32};
    for(unsigned wi{}; wi < 2; ++wi)
    {
        for(unsigned kind{}; kind < 3; ++kind)
        {
            char source[512]{};
            auto const width = widths[wi];
            if(kind == 0)
            {
                ::std::snprintf(source, sizeof(source),
                                "module top(input [%u:0] a, input [%u:0] b, output [%u:0] y); assign y = a + b; endmodule",
                                width - 1, width - 1, width - 1);
            }
            else if(kind == 1)
            {
                ::std::snprintf(source, sizeof(source),
                                "module top(input [%u:0] a, input [%u:0] b, output reg [%u:0] y); always_comb y = a + b; endmodule",
                                width - 1, width - 1, width - 1);
            }
            else
            {
                ::std::snprintf(source, sizeof(source),
                                "module top(input clk, input [%u:0] a, input [%u:0] b, output reg [%u:0] y); always_ff @(posedge clk) y <= a + b; endmodule",
                                width - 1, width - 1, width - 1);
            }
            fixture f{};
            ::std::size_t length{};
            while(source[length] != '\0') { ++length; }
            if(!f.build(u8sv{reinterpret_cast<char8_t const*>(source), length}, true)) { return false; }
            counts[wi][kind] = f.models();
        }
        // One combinational network must serve the entire vector, just as for continuous assignment.
        if(counts[wi][1] > counts[wi][0] + 2 || counts[wi][2] > counts[wi][0] + 3 * widths[wi] + 4)
        {
            ::std::fprintf(stderr, "vector RHS duplicated at width %u: assign=%zu comb=%zu ff=%zu\n",
                           widths[wi], counts[wi][0], counts[wi][1], counts[wi][2]);
            return false;
        }
    }
    for(unsigned kind{}; kind < 3; ++kind)
    {
        if(counts[1][kind] > 2 * counts[0][kind] + 8)
        {
            ::std::fprintf(stderr, "superlinear vector RHS model growth: kind=%u width16=%zu width32=%zu\n",
                           kind, counts[0][kind], counts[1][kind]);
            return false;
        }
    }
    fixture case_selector{};
    if(!case_selector.build(u8R"(
module top(input [31:0] a, input [31:0] b, output reg y);
  always_comb begin
    case (a + b)
      32'd0: y = 1'b1;
      default: y = 1'b0;
    endcase
  end
endmodule
)", true)) { return false; }
    auto const case_count = case_selector.models();
    if(case_count > counts[1][0] + 3 * 32 + 10)
    {
        ::std::fprintf(stderr, "case selector RHS duplicated: assign=%zu case=%zu\n", counts[1][0], case_count);
        return false;
    }
    ::std::fprintf(stderr, "vector RHS model counts: width16 assign=%zu comb=%zu ff=%zu; width32 assign=%zu comb=%zu ff=%zu\n",
                   counts[0][0], counts[0][1], counts[0][2], counts[1][0], counts[1][1], counts[1][2]);
    return true;
}

bool check_comb()
{
    fixture f{};
    if(!f.build(u8R"(
module top(input [2:0] a, input [2:0] b,
           output reg [2:0] sum, output reg [2:0] difference, output reg [2:0] rotated, output reg [2:0] selected);
  reg [2:0] temporary;
  always_comb begin
    sum = a + b;
    difference = a - b;
    temporary = a;
    temporary = {temporary[1:0], temporary[2]};
    temporary = temporary + b;
    temporary = temporary + b;
    rotated = temporary;
    case (a + b)
      (a - b): selected = 3'd1;
      3'd7: selected = 3'd2;
      default: selected = 3'd0;
    endcase
  end
endmodule
)")) { return false; }
    if(!f.circuit.analyze()) { return false; }
    for(unsigned a{}; a < 8; ++a)
    {
        for(unsigned b{}; b < 8; ++b)
        {
            if(!f.set_bus(u8"a", a) || !f.set_bus(u8"b", b)) { return false; }
            f.settle();
            auto const rotated = ((a << 1) | (a >> 2)) & 7u;
            auto const sum = (a + b) & 7u;
            auto const difference = (a - b) & 7u;
            auto const selected = sum == difference ? 1u : (sum == 7u ? 2u : 0u);
            if(!f.expect_bus(u8"sum", (a + b) & 7u) || !f.expect_bus(u8"difference", (a - b) & 7u) ||
               !f.expect_bus(u8"rotated", (rotated + 2 * b) & 7u) || !f.expect_bus(u8"selected", selected))
            {
                ::std::fprintf(stderr, "combinational vector/cache mismatch: a=%u b=%u\n", a, b);
                return false;
            }
        }
    }
    // Four-valued arithmetic must remain pessimistic across the complete shared RHS.
    for(auto unknown : {state::indeterminate_state, state::high_impedence_state})
    {
        if(!f.set_bus(u8"a", 0) || !f.set_bus(u8"b", 0) || !f.set(u8"a[2]", unknown)) { return false; }
        f.settle();
        for(auto name : {u8sv{u8"sum[0]"}, u8sv{u8"sum[1]"}, u8sv{u8"sum[2]"},
                         u8sv{u8"difference[0]"}, u8sv{u8"difference[1]"}, u8sv{u8"difference[2]"}})
        {
            auto* p = f.find(name);
            if(p == nullptr || p->node->node_information.dn.state != state::indeterminate_state)
            {
                ::std::fprintf(stderr, "shared vector arithmetic lost X/Z propagation\n");
                return false;
            }
        }
    }
    return true;
}

bool check_macro_sharing()
{
    fixture single{};
    fixture shared{};
    if(!single.build(u8R"(
module top(input [31:0] a, input [31:0] b, output reg [31:0] y);
  always_comb y = a + b;
endmodule
)", true, true) || !shared.build(u8R"(
module top(input [31:0] a, input [31:0] b, output reg [31:0] y, output reg [31:0] z);
  always_comb begin y = a + b; z = a + b; end
endmodule
)", true, true)) { return false; }
    auto const single_macros = single.adder_macros();
    auto const shared_macros = shared.adder_macros();
    if(single_macros == 0 || shared_macros != single_macros)
    {
        ::std::fprintf(stderr, "adder macro conversion lost cross-statement sharing: one-output=%zu two-output=%zu\n",
                       single_macros, shared_macros);
        return false;
    }
    // Extra output probes and buffers are linear in width; no second arithmetic network is needed.
    if(shared.models() > single.models() + 2 * 32 + 4)
    {
        ::std::fprintf(stderr, "two-output adder unexpectedly duplicated: one=%zu two=%zu\n", single.models(), shared.models());
        return false;
    }
    fixture small{};
    if(!small.build(u8R"(
module top(input [2:0] a, input [2:0] b, output reg [2:0] y, output reg [2:0] z);
  always_comb begin y = a + b; z = a + b; end
endmodule
)", true, true) || !small.circuit.analyze()) { return false; }
    for(unsigned a{}; a < 8; ++a)
    {
        for(unsigned b{}; b < 8; ++b)
        {
            if(!small.set_bus(u8"a", a) || !small.set_bus(u8"b", b)) { return false; }
            small.settle();
            if(!small.expect_bus(u8"y", (a + b) & 7u) || !small.expect_bus(u8"z", (a + b) & 7u))
            {
                ::std::fprintf(stderr, "shared adder macro mismatch: a=%u b=%u\n", a, b);
                return false;
            }
        }
    }
    return true;
}

bool check_ff()
{
    fixture f{};
    if(!f.build(u8R"(
module top(input clk, input rst_n, input [2:0] a, input [2:0] b,
           output reg [2:0] q, output reg [2:0] previous);
  always_ff @(posedge clk or negedge rst_n) begin
    if(!rst_n) begin q <= 3'd0; previous <= 3'd0; end
    else begin q <= q + a; previous <= q + b; end
  end
endmodule
)")) { return false; }
    if(!f.circuit.analyze()) { return false; }
    if(!f.set(u8"clk", state::false_state) || !f.set(u8"rst_n", state::false_state)) { return false; }
    f.settle();
    if(!f.expect_bus(u8"q", 0) || !f.expect_bus(u8"previous", 0)) { return false; }
    if(!f.set(u8"rst_n", state::true_state)) { return false; }
    f.settle();
    unsigned q{};
    unsigned previous{};
    for(unsigned a{}; a < 8; ++a)
    {
        for(unsigned b{}; b < 8; ++b)
        {
            if(!f.set(u8"clk", state::false_state)) { return false; }
            f.settle();
            if(!f.set_bus(u8"a", a) || !f.set_bus(u8"b", b)) { return false; }
            f.settle();
            if(!f.expect_bus(u8"q", q) || !f.expect_bus(u8"previous", previous)) { return false; }
            previous = (q + b) & 7u;
            q = (q + a) & 7u;
            if(!f.set(u8"clk", state::true_state)) { return false; }
            f.settle();
            if(!f.expect_bus(u8"q", q) || !f.expect_bus(u8"previous", previous))
            {
                ::std::fprintf(stderr, "nonblocking vector old-value mismatch: a=%u b=%u expected q=%u previous=%u\n",
                               a, b, q, previous);
                return false;
            }
        }
    }
    return true;
}
}  // namespace

int main()
{
    if(!check_counts()) { return 1; }
    if(!check_comb()) { return 2; }
    if(!check_ff()) { return 3; }
    if(!check_macro_sharing()) { return 4; }
    return 0;
}
