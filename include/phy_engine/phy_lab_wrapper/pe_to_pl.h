#pragma once

#include "physicslab.h"
#include "pe_model_id.h"
#include "async_reset.h"
#include "ff_complement.h"

#include <phy_engine/model/model_refs/base.h>
#include <phy_engine/netlist/netlist.h>

#include <cstddef>
#include <cstdint>
#include <algorithm>
#include <functional>
#include <memory>
#include <optional>
#include <string>
#include <string_view>
#include <unordered_map>
#include <utility>
#include <vector>

namespace phy_engine::phy_lab_wrapper::pe_to_pl
{
struct pl_endpoint
{
    std::string element_identifier{};
    int pin{};
};

struct net
{
    ::phy_engine::model::node_t const* pe_node{};
    std::vector<pl_endpoint> endpoints{};
};

struct options
{
    // All elements are placed at this fixed position for now (router will reposition later).
    position fixed_pos{0.0, 0.0, 0.0};

    // If true, use element-xyz coordinates in the generated .sav.
    bool element_xyz_coords{false};

    // Keep higher-level PL macro elements when possible (e.g., COUNTER4 -> "Counter").
    bool keep_pl_macros{true};

    // If true, include PE linear/passive models (e.g., Resistance, VDC) in the export.
    // Default is false to preserve legacy behavior where PE->PL was digital-only.
    bool include_linear{false};

    // If true, add a "Ground Component" element and connect PE ground_node to it.
    // Useful for mixed-signal exports; ignored unless `include_linear` (or other analog models) create ground connections.
    bool include_ground{false};

    // If true, generate PL wires for each PE net (node) from collected endpoints.
    bool generate_wires{true};

    // If true, include unknown/unsupported PE digital models as placeholders.
    // Default is false because PE->PL is expected to be explicit about what is supported.
    bool keep_unknown_as_placeholders{false};

    // If true, drop unconnected PE `INPUT` models (i.e. the input pin's node has no other pins).
    // Default is false to preserve a faithful PE->PL element mapping.
    bool drop_dangling_logic_inputs{false};

    // Use a D/JK cell's existing ~Q output for directly driven NOT(Q).
    // Control cones and ambiguous/mixed nets retain their original elements.
    bool use_ff_complementary_outputs{false};

    struct placement_context
    {
        std::string_view pe_model_name;      // e.g. "OUTPUT"
        std::string_view pe_instance_name;   // e.g. "pix[0]" (may be empty)
        std::string_view pl_model_id;        // e.g. "Logic Output"
        bool is_big_element{};
    };

    // Optional hook to override per-element placement (no auto-placer is provided here).
    // Return std::nullopt to fall back to `fixed_pos`.
    std::function<std::optional<position>(placement_context const&)> element_placer{};
};

struct result
{
    experiment ex{};
    std::vector<net> nets{};
    std::vector<std::string> warnings{};
    // Best-effort mapping for downstream tooling (e.g., multi-pass layout): PE model ptr -> PL element id.
    // Only contains entries for PE models that were actually converted into PL elements.
    std::unordered_map<::phy_engine::model::model_base const*, std::string> element_by_pe_model{};
};

namespace detail
{
inline std::string u8sv_to_string(::fast_io::u8string_view v)
{
    return std::string(reinterpret_cast<char const*>(v.data()), v.size());
}

inline std::string u8str_to_string(::fast_io::u8string const& v)
{
    return std::string(reinterpret_cast<char const*>(v.data()), v.size());
}

struct pl_model_mapping
{
    std::string model_id{};
    bool is_big_element{};

    // Map from PE pin index -> PL pin index; missing entries are ignored.
    std::unordered_map<std::size_t, int> pe_to_pl_pin{};
};

inline pl_model_mapping identity_mapping(std::string mid, std::size_t pin_count, bool big = false)
{
    pl_model_mapping m{};
    m.model_id = std::move(mid);
    m.is_big_element = big;
    m.pe_to_pl_pin.reserve(pin_count);
    for(std::size_t i{}; i < pin_count; ++i) { m.pe_to_pl_pin.emplace(i, static_cast<int>(i)); }
    return m;
}

inline pl_model_mapping map_pe_model_to_pl(::phy_engine::model::model_base const& mb, options const& opt, std::vector<std::string>& warnings)
{
    auto const name_u8 = (mb.ptr == nullptr) ? ::fast_io::u8string_view{} : mb.ptr->get_model_name();
    auto const name = u8sv_to_string(name_u8);

    // Linear / passive
    if(opt.include_linear)
    {
        if(name == "Resistance") { return identity_mapping(std::string(pl_model_id::resistor), 2); }
        if(name == "VDC") { return identity_mapping(std::string(pl_model_id::battery_source), 2); }
        if(name == "capacitor") { return identity_mapping(std::string(pl_model_id::basic_capacitor), 2); }
        if(name == "inductor") { return identity_mapping(std::string(pl_model_id::basic_inductor), 2); }
    }

    // Digital I/O
    if(name == "INPUT") { return identity_mapping(std::string(pl_model_id::logic_input), 1); }
    if(name == "OUTPUT") { return identity_mapping(std::string(pl_model_id::logic_output), 1); }

    // Controllers
    if(name == "Comparator") { return identity_mapping(std::string(pl_model_id::comparator), 3); }

    // Basic gates
    if(name == "YES") { return identity_mapping(std::string(pl_model_id::yes_gate), 2); }
    if(name == "NOT") { return identity_mapping(std::string(pl_model_id::no_gate), 2); }
    if(name == "AND") { return identity_mapping(std::string(pl_model_id::and_gate), 3); }
    if(name == "OR") { return identity_mapping(std::string(pl_model_id::or_gate), 3); }
    if(name == "XOR") { return identity_mapping(std::string(pl_model_id::xor_gate), 3); }
    if(name == "XNOR") { return identity_mapping(std::string(pl_model_id::xnor_gate), 3); }
    if(name == "NAND") { return identity_mapping(std::string(pl_model_id::nand_gate), 3); }
    if(name == "NOR") { return identity_mapping(std::string(pl_model_id::nor_gate), 3); }
    if(name == "IMP") { return identity_mapping(std::string(pl_model_id::imp_gate), 3); }
    if(name == "NIMP") { return identity_mapping(std::string(pl_model_id::nimp_gate), 3); }

    // Arithmetic blocks
    if(name == "HALF_ADDER")
    {
        pl_model_mapping m{};
        m.model_id = std::string(pl_model_id::half_adder);
        m.is_big_element = true;
        // physicsLab(Half Adder) pin order:
        //   outputs: 0=S, 1=C
        //   inputs : 2=B, 3=A
        // PE(HALF_ADDER): ia(A), ib(B), s(S), c(C)
        m.pe_to_pl_pin = {{0, 3}, {1, 2}, {2, 0}, {3, 1}};
        return m;
    }
    if(name == "FULL_ADDER")
    {
        pl_model_mapping m{};
        m.model_id = std::string(pl_model_id::full_adder);
        m.is_big_element = true;
        // physicsLab(Full Adder) pin order:
        //   outputs: 0=S, 1=Cout
        //   inputs : 2=B, 3=Cin, 4=A
        // PE(FULL_ADDER): ia(A), ib(B), cin(Cin), s(S), cout(Cout)
        m.pe_to_pl_pin = {{0, 4}, {1, 2}, {2, 3}, {3, 0}, {4, 1}};
        return m;
    }
    if(name == "HALF_SUB")
    {
        pl_model_mapping m{};
        m.model_id = std::string(pl_model_id::half_subtractor);
        m.is_big_element = true;
        // physicsLab(Half Subtractor) pin order:
        //   outputs: 0=D, 1=Bout
        //   inputs : 2=B, 3=A
        // PE(HALF_SUB): ia(A), ib(B), d(D), b(Bout)
        m.pe_to_pl_pin = {{0, 3}, {1, 2}, {2, 0}, {3, 1}};
        return m;
    }
    if(name == "FULL_SUB")
    {
        pl_model_mapping m{};
        m.model_id = std::string(pl_model_id::full_subtractor);
        m.is_big_element = true;
        // physicsLab(Full Subtractor) pin order:
        //   outputs: 0=D, 1=Bout
        //   inputs : 2=B, 3=Bin, 4=A
        // PE(FULL_SUB): ia(A), ib(B), bin(Bin), d(D), bout(Bout)
        m.pe_to_pl_pin = {{0, 4}, {1, 2}, {2, 3}, {3, 0}, {4, 1}};
        return m;
    }
	    if(name == "MUL2")
	    {
	        pl_model_mapping m{};
	        m.model_id = std::string(pl_model_id::multiplier);
	        m.is_big_element = true;
	        // PE(MUL2): a0, a1, b0, b1, p0, p1, p2, p3
	        // PL(Multiplier) pin order (PhysicsLab):
	        //   outputs: 0=Q1, 1=Q2, 2=Q3, 3=Q4
	        //   inputs : 4=B1, 5=B2, 6=A1, 7=A2
	        // Fix: The in-app labels are reversed for A/B and Q bit order for the exported layout:
	        //   A1<->A2, B1<->B2, Q1<->Q4, Q2<->Q3.
	        m.pe_to_pl_pin = {{0, 7}, {1, 6}, {2, 5}, {3, 4}, {4, 3}, {5, 2}, {6, 1}, {7, 0}};
	        return m;
	    }

// Sequential blocks
    if(name == "DFF")
    {
        pl_model_mapping m{};
        m.model_id = std::string(pl_model_id::d_flipflop);
        m.is_big_element = true;
        // PE(DFF): d, clk, q  ->  PL(D Flipflop): o_up(Q), o_low(~Q), i_up(D), i_low(CLK)
        m.pe_to_pl_pin = {{0, 2}, {1, 3}, {2, 0}};
        return m;
    }
    if(name == "TFF") { return identity_mapping(std::string(pl_model_id::t_flipflop), 3); }
    if(name == "T_BAR_FF") { return identity_mapping(std::string(pl_model_id::real_t_flipflop), 3); }
    if(name == "JKFF")
    {
        pl_model_mapping m{};
        m.model_id = std::string(pl_model_id::jk_flipflop);
        m.is_big_element = true;
        // PE: J,K,CLK,Q. PhysicsLab: Q,~Q,J,K,CLK.
        m.pe_to_pl_pin = {{0, 2}, {1, 3}, {2, 4}, {3, 0}};
        return m;
    }

    // Macros / larger blocks
    if(opt.keep_pl_macros)
    {
        if(name == "COUNTER4") { return identity_mapping(std::string(pl_model_id::counter), 6, true); }
        if(name == "RANDOM_GENERATOR4") { return identity_mapping(std::string(pl_model_id::random_generator), 6, true); }
    }

    // Bus I/O macros (no smaller PL primitives available today).
    if(name == "EIGHT_BIT_INPUT") { return identity_mapping(std::string(pl_model_id::eight_bit_input), 8, true); }
    if(name == "EIGHT_BIT_DISPLAY") { return identity_mapping(std::string(pl_model_id::eight_bit_display), 8, true); }

    // Schmitt trigger (if present in PL, keep it; otherwise it can still be used for layout-only export).
    if(name == "SCHMITT_TRIGGER") { return identity_mapping(std::string(pl_model_id::schmitt_trigger), 2); }

    // PE-only digital primitives -> best-effort degradation for layout export.
    if(name == "RESOLVE2")
    {
        warnings.push_back("pe_to_pl: degrading RESOLVE2 -> Or Gate (drops Z/X resolution semantics)");
        return identity_mapping(std::string(pl_model_id::or_gate), 3);
    }
    if(name == "CASE_EQ")
    {
        warnings.push_back("pe_to_pl: degrading CASE_EQ -> Xnor Gate (drops X/Z-aware === semantics)");
        return identity_mapping(std::string(pl_model_id::xnor_gate), 3);
    }
    if(name == "IS_UNKNOWN")
    {
        warnings.push_back("pe_to_pl: degrading IS_UNKNOWN -> Yes Gate (drops X/Z detection semantics)");
        return identity_mapping(std::string(pl_model_id::yes_gate), 2);
    }
    if(name == "TRI")
    {
        warnings.push_back("pe_to_pl: degrading TRI -> Yes Gate (drops enable/Z semantics)");
        pl_model_mapping m{};
        m.model_id = std::string(pl_model_id::yes_gate);
        m.pe_to_pl_pin.emplace(0, 0);  // i
        m.pe_to_pl_pin.emplace(2, 1);  // o
        return m;
    }
    if(name == "DLATCH")
    {
        warnings.push_back("pe_to_pl: degrading DLATCH -> D Flipflop (treats en as clk)");
        pl_model_mapping m{};
        m.model_id = std::string(pl_model_id::d_flipflop);
        m.is_big_element = true;
        // PE(DLATCH): d, en, q  ->  PL(D Flipflop): o_up(Q), o_low(~Q), i_up(D), i_low(CLK=en)
        m.pe_to_pl_pin = {{0, 2}, {1, 3}, {2, 0}};
        return m;
    }
    if(name == "DFF_ARSTN")
    {
        // convert() expands this model into a shared reset-storage bank.
        throw std::runtime_error("pe_to_pl: DFF_ARSTN requires asynchronous-reset expansion");
    }
    if(name == "TICK_DELAY")
    {
        warnings.push_back("pe_to_pl: degrading TICK_DELAY -> Yes Gate (drops #delay/tick semantics)");
        return identity_mapping(std::string(pl_model_id::yes_gate), 2);
    }

    // Explicitly excluded/high-complexity models (not exported as PL circuits).
    if(name == "VERILOG_MODULE" || name == "VERILOG_PORTS")
    {
        throw std::runtime_error("pe_to_pl: unsupported conversion (excluded model): " + name);
    }

    if(opt.keep_unknown_as_placeholders)
    {
        // Generic placeholder (keeps at least a node with 2 pins for routing experiments).
        warnings.push_back("pe_to_pl: unknown PE digital model '" + name + "' -> placeholder Yes Gate");
        return identity_mapping(std::string(pl_model_id::yes_gate), 2);
    }

    return {};
}

inline void try_set_pl_properties_for_element(experiment& ex,
                                              std::string const& element_id,
                                              ::phy_engine::model::model_base const& mb,
                                              std::vector<std::string>& warnings)
{
    if(mb.ptr == nullptr) { return; }
    auto const name = u8sv_to_string(mb.ptr->get_model_name());

    // Keep PE instance name for downstream layout / debug.
    if(!mb.name.empty())
    {
        ex.get_element(element_id).data()["Label"] = u8str_to_string(mb.name);
    }

    if(name == "INPUT")
    {
        auto v = mb.ptr->get_attribute(0);
        if(v.type != ::phy_engine::model::variant_type::digital) { return; }
        int sw{};
        if(v.digital == ::phy_engine::model::digital_node_statement_t::true_state) { sw = 1; }
        else if(v.digital == ::phy_engine::model::digital_node_statement_t::false_state) { sw = 0; }
        else
        {
            warnings.push_back("pe_to_pl: Logic Input initial state is X/Z; defaulting to 0");
            sw = 0;
        }
        ex.get_element(element_id).data()["Properties"]["开关"] = static_cast<double>(sw);
    }

    if(name == "EIGHT_BIT_INPUT")
    {
        auto value = mb.ptr->get_attribute(0);
        if(value.type == ::phy_engine::model::variant_type::ui8)
        {
            ex.get_element(element_id).data()["Properties"]["十进制"] = static_cast<double>(value.ui8);
        }
    }

    if(name == "Resistance")
    {
        auto v = mb.ptr->get_attribute(0);
        if(v.type != ::phy_engine::model::variant_type::d) { return; }
        ex.get_element(element_id).data()["Properties"]["电阻"] = v.d;
    }

    if(name == "VDC")
    {
        auto v = mb.ptr->get_attribute(0);
        if(v.type != ::phy_engine::model::variant_type::d) { return; }
        ex.get_element(element_id).data()["Properties"]["电压"] = v.d;
    }

    if(name == "Comparator")
    {
        auto ll = mb.ptr->get_attribute(0);
        auto hl = mb.ptr->get_attribute(1);
        if(ll.type == ::phy_engine::model::variant_type::d) { ex.get_element(element_id).data()["Properties"]["低电平"] = ll.d; }
        if(hl.type == ::phy_engine::model::variant_type::d) { ex.get_element(element_id).data()["Properties"]["高电平"] = hl.d; }
        ex.get_element(element_id).data()["Properties"]["锁定"] = 1.0;
    }
}

// Virtual nets keep the caller's PE node pointers intact. Only endpoint lists
// are created: exporting never mutates or clones the source netlist.
class pl_async_emitter
{
    result& out_;
    options const& opt_;
    std::string one_{};
public:
    using signal = std::vector<pl_endpoint>*;
    signal one_net_{};
    std::unordered_map<::phy_engine::model::node_t const*, std::vector<pl_endpoint>>& external;
    std::vector<std::unique_ptr<std::vector<pl_endpoint>>> internal;
    pl_async_emitter(result& out, options const& opt,
                     std::unordered_map<::phy_engine::model::node_t const*, std::vector<pl_endpoint>>& nets)
        : out_(out),opt_(opt),external(nets) {}
    signal node()
    {
        internal.push_back(std::make_unique<std::vector<pl_endpoint>>());
        return internal.back().get();
    }
    signal original(::phy_engine::model::node_t const* value)
    {
        if(!value) { throw std::runtime_error("pe_to_pl: asynchronous flipflop has an unconnected required pin"); }
        return &external[value];
    }
    std::string element(std::string_view model_id, bool big=false)
    {
        auto pos=opt_.fixed_pos;
        if(opt_.element_placer)
        {
            options::placement_context context{"ASYNC_RESET_BANK",{},model_id,big};
            if(auto p=opt_.element_placer(context)) { pos=*p; }
        }
        return out_.ex.add_circuit_element(std::string(model_id),pos,opt_.element_xyz_coords,big);
    }
    void binary(std::string_view model_id,signal a,signal b,signal output)
    {
        auto id=element(model_id);
        a->push_back({id,0}); b->push_back({id,1}); output->push_back({std::move(id),2});
    }
    void gate(async_reset::gate_kind kind,signal a,signal b,signal output)
    {
        if(kind==async_reset::gate_kind::not_gate)
        {
            auto id=element(pl_model_id::no_gate);
            a->push_back({id,0}); output->push_back({std::move(id),1}); return;
        }
        std::string_view id;
        switch(kind)
        {
            case async_reset::gate_kind::and_gate: id=pl_model_id::and_gate; break;
            case async_reset::gate_kind::nimp_gate: id=pl_model_id::nimp_gate; break;
            case async_reset::gate_kind::nor_gate: id=pl_model_id::nor_gate; break;
            case async_reset::gate_kind::or_gate: id=pl_model_id::or_gate; break;
            case async_reset::gate_kind::xor_gate: id=pl_model_id::xor_gate; break;
            default: throw std::runtime_error("pe_to_pl: unsupported asynchronous-bank gate");
        }
        binary(id,a,b,output);
    }
    void toggle(signal clock,signal output)
    {
        if(one_.empty())
        {
            one_=element(pl_model_id::logic_input);
            out_.ex.get_element(one_).data()["Properties"]["开关"]=1.0;
            one_net_=node(); one_net_->push_back({one_,0});
        }
        auto id=element(pl_model_id::jk_flipflop,true);
        // PhysicsLab JK: Q,~Q,J,K,CLK.
        one_net_->push_back({id,2}); one_net_->push_back({id,3});
        clock->push_back({id,4}); output->push_back({std::move(id),0});
    }
    void latch_high(signal clock,signal output)
    {
        if(one_.empty())
        {
            one_=element(pl_model_id::logic_input);
            out_.ex.get_element(one_).data()["Properties"]["开关"]=1.0;
            one_net_=node(); one_net_->push_back({one_,0});
        }
        auto id=element(pl_model_id::d_flipflop,true);
        one_net_->push_back({id,2}); clock->push_back({id,3}); output->push_back({std::move(id),0});
    }
};
}  // namespace detail

inline result convert(::phy_engine::netlist::netlist const& nl, options const& opt = {})
{
    result out;
    out.ex = experiment::create(experiment_type::circuit);

    std::optional<std::string> ground_element_id{};

    std::unordered_map<::phy_engine::model::node_t const*, std::vector<pl_endpoint>> node_eps{};
    detail::pl_async_emitter async_emitter{out,opt,node_eps};
    async_reset::bank_core<detail::pl_async_emitter::signal,detail::pl_async_emitter> async_banks{async_emitter};

    // PE model -> PL element id + per-pin mapping.
    struct mapped_element
    {
        std::string element_id{};
        std::unordered_map<std::size_t, int> pe_to_pl_pin{};
    };
    std::unordered_map<::phy_engine::model::model_base const*, mapped_element> model_map{};
    auto const complementary=opt.use_ff_complementary_outputs
        ? detail::complementary_ff_inverters(nl)
        : decltype(detail::complementary_ff_inverters(nl)){};

    // 1) Create PL elements.
    for(auto const& mb: nl.models)
    {
        for(auto const* m = mb.begin; m != mb.curr; ++m)
        {
            if(m->type != ::phy_engine::model::model_type::normal) { continue; }
            if(m->ptr == nullptr) { continue; }
            if(complementary.contains(m)) { continue; }
            auto const dt = m->ptr->get_device_type();
            if(dt != ::phy_engine::model::model_device_type::digital)
            {
                if(!(opt.include_linear && dt == ::phy_engine::model::model_device_type::linear)) { continue; }
            }

            auto const native_name=detail::u8sv_to_string(m->ptr->get_model_name());
            bool const asynchronous=native_name=="DFF_ARSTN";
            auto mapping = asynchronous ? detail::pl_model_mapping{
                std::string(pl_model_id::d_flipflop),true,{}}
                : detail::map_pe_model_to_pl(*m, opt, out.warnings);
            if(mapping.model_id.empty())
            {
                auto const name_u8 = m->ptr->get_model_name();
                auto const name = detail::u8sv_to_string(name_u8);
                throw std::runtime_error("pe_to_pl: unsupported conversion for PE digital model: " + name);
            }

            // Optionally drop dangling Logic Inputs (PE INPUT models with no connections).
            // This commonly happens after aggressive synthesis/optimization where unused constants/ports remain.
            if(opt.drop_dangling_logic_inputs && mapping.model_id == pl_model_id::logic_input)
            {
                auto pv = m->ptr->generate_pin_view();
                if(pv.size >= 1)
                {
                    auto const* node = pv.pins[0].nodes;
                    if(node == nullptr || node->pins.size() <= 1) { continue; }
                }
            }

            position pos = opt.fixed_pos;
            if(opt.element_placer)
            {
                auto const pe_model_name = detail::u8sv_to_string(m->ptr->get_model_name());
                auto const pe_instance_name = detail::u8str_to_string(m->name);
                options::placement_context ctx{
                    .pe_model_name = pe_model_name,
                    .pe_instance_name = pe_instance_name,
                    .pl_model_id = mapping.model_id,
                    .is_big_element = mapping.is_big_element,
                };
                if(auto p = opt.element_placer(ctx))
                {
                    pos = *p;
                }
            }

            auto id = out.ex.add_circuit_element(mapping.model_id, pos, opt.element_xyz_coords, mapping.is_big_element);
            out.element_by_pe_model.emplace(m, id);
            if(asynchronous)
            {
                auto pins=m->ptr->generate_pin_view();
                if(pins.size!=4) { throw std::runtime_error("pe_to_pl: invalid asynchronous flipflop pins"); }
                auto reset=m->ptr->get_attribute(0),initial=m->ptr->get_attribute(1);
                using logic=::phy_engine::model::digital_node_statement_t;
                if(reset.type!=::phy_engine::model::variant_type::digital ||
                   (reset.digital!=logic::false_state && reset.digital!=logic::true_state))
                { throw std::runtime_error("pe_to_pl: PhysicsLab cannot represent an X/Z asynchronous reset value"); }
                if(initial.type!=::phy_engine::model::variant_type::digital || initial.digital!=logic::false_state)
                { out.warnings.push_back("pe_to_pl: DFF_ARSTN initial Q is not representable; initialize the circuit with reset before observing Q"); }
                auto data=async_emitter.original(pins.pins[0].nodes);
                auto clock=async_emitter.original(pins.pins[1].nodes);
                auto reset_n=async_emitter.original(pins.pins[2].nodes);
                auto output=async_emitter.original(pins.pins[3].nodes);
                auto valid=async_banks.validity(clock,reset_n,false);
                auto raw=async_emitter.node();
                data->push_back({id,2}); clock->push_back({id,3}); raw->push_back({id,0});
                async_emitter.binary(reset.digital==logic::true_state ? pl_model_id::imp_gate : pl_model_id::and_gate,valid,raw,output);
                detail::try_set_pl_properties_for_element(out.ex,id,*m,out.warnings);
                continue;
            }
            model_map.emplace(m, mapped_element{std::move(id), std::move(mapping.pe_to_pl_pin)});

            detail::try_set_pl_properties_for_element(out.ex, model_map[m].element_id, *m, out.warnings);
        }
    }

    for(auto const& [inverter,ff]: complementary)
    {
        auto found=model_map.find(ff);
        if(found==model_map.end()) { throw std::runtime_error("pe_to_pl: missing complementary-output flipflop"); }
        auto* output=inverter->ptr->generate_pin_view().pins[1].nodes;
        node_eps[output].push_back({found->second.element_id,1});
    }

    if(opt.include_ground)
    {
        ground_element_id = out.ex.add_circuit_element(std::string(pl_model_id::ground_component), opt.fixed_pos, opt.element_xyz_coords, false);
    }

    // 2) Collect nets (PE node -> list of PL endpoints).
    for(auto const& mb: nl.models)
    {
        for(auto const* m = mb.begin; m != mb.curr; ++m)
        {
            if(m->type != ::phy_engine::model::model_type::normal) { continue; }
            if(m->ptr == nullptr) { continue; }
            auto const dt = m->ptr->get_device_type();
            if(dt != ::phy_engine::model::model_device_type::digital)
            {
                if(!(opt.include_linear && dt == ::phy_engine::model::model_device_type::linear)) { continue; }
            }

            auto it_m = model_map.find(m);
            if(it_m == model_map.end()) { continue; }

            auto pv = m->ptr->generate_pin_view();
            for(std::size_t pi{}; pi < pv.size; ++pi)
            {
                auto const* node = pv.pins[pi].nodes;
                if(node == nullptr) { continue; }

                auto it_pin = it_m->second.pe_to_pl_pin.find(pi);
                if(it_pin == it_m->second.pe_to_pl_pin.end()) { continue; }

                node_eps[node].push_back(pl_endpoint{it_m->second.element_id, it_pin->second});
            }
        }
    }

    if(ground_element_id)
    {
        node_eps[__builtin_addressof(nl.ground_node)].push_back(pl_endpoint{*ground_element_id, 0});
    }

    out.nets.reserve(node_eps.size()+async_emitter.internal.size());
    auto finish_net=[&](::phy_engine::model::node_t const* pe_node,std::vector<pl_endpoint>& eps)
    {
        // De-duplicate endpoints (same element/pin can appear multiple times if the PE side re-attaches).
        std::sort(eps.begin(), eps.end(), [](pl_endpoint const& a, pl_endpoint const& b) {
            if(a.element_identifier != b.element_identifier) { return a.element_identifier < b.element_identifier; }
            return a.pin < b.pin;
        });
        eps.erase(std::unique(eps.begin(), eps.end(), [](pl_endpoint const& a, pl_endpoint const& b) {
                      return a.element_identifier == b.element_identifier && a.pin == b.pin;
                  }),
                  eps.end());

        if(opt.generate_wires && eps.size() >= 2)
        {
            // Create a star topology: connect the first endpoint to all others.
            // This preserves net connectivity without needing geometry-based routing.
            auto const& root = eps.front();
            for(std::size_t i{1}; i < eps.size(); ++i)
            {
                auto const& e = eps[i];
                out.ex.connect(root.element_identifier, root.pin, e.element_identifier, e.pin);
            }
        }

        out.nets.push_back(net{pe_node,std::move(eps)});
    };
    for(auto& kv: node_eps) { finish_net(kv.first,kv.second); }
    for(auto& internal: async_emitter.internal) { finish_net(nullptr,*internal); }
    return out;
}
}  // namespace phy_engine::phy_lab_wrapper::pe_to_pl
