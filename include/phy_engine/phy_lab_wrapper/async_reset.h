#pragma once

#include <phy_engine/netlist/operation.h>
#include <phy_engine/model/models/digital/combinational/d_ff.h>
#include <phy_engine/model/models/digital/combinational/jk_ff.h>
#include <phy_engine/model/models/digital/logical/and.h>
#include <phy_engine/model/models/digital/logical/input.h>
#include <phy_engine/model/models/digital/logical/non_implication.h>
#include <phy_engine/model/models/digital/logical/nor.h>
#include <phy_engine/model/models/digital/logical/not.h>
#include <phy_engine/model/models/digital/logical/or.h>
#include <phy_engine/model/models/digital/logical/xor.h>

#include <initializer_list>
#include <stdexcept>
#include <utility>
#include <vector>

namespace phy_engine::phy_lab_wrapper::async_reset
{
enum class gate_kind { and_gate, not_gate, nimp_gate, nor_gate, or_gate, xor_gate };

// Shared implementation for native PE and virtual PhysicsLab export graphs.
// Emitter provides node(), gate(kind,a,b,out), toggle(clock,out), and
// latch_high(clock,out); both flipflops start with the physical cell's Q=0.
template<class Signal, class Emitter>
class bank_core
{
    Emitter& emit_;
    struct group { Signal clock, reset, valid; bool positive; };
    std::vector<group> groups_{};
    std::vector<std::pair<Signal,Signal>> reset_inverses_{};

    Signal gate(gate_kind kind, Signal a, Signal b = {})
    {
        auto out=emit_.node(); emit_.gate(kind,a,b,out); return out;
    }
public:
    explicit bank_core(Emitter& emitter): emit_(emitter) {}

    Signal validity(Signal clock, Signal raw_reset, bool reset_positive)
    {
        for(auto const& group: groups_)
        { if(group.clock==clock && group.reset==raw_reset && group.positive==reset_positive) { return group.valid; } }
        auto active=raw_reset;
        if(!reset_positive)
        {
            bool found{};
            for(auto const& inverse: reset_inverses_)
            { if(inverse.first==raw_reset) { active=inverse.second; found=true; break; } }
            if(!found) { active=gate(gate_kind::not_gate,raw_reset); reset_inverses_.push_back({raw_reset,active}); }
        }
        auto phase=emit_.node(); emit_.toggle(clock,phase);
        // This SR latch follows phase only while the RAW reset is active.
        // On simultaneous release/clock, both controls are zero irrespective
        // of the pending polarity inverter, so it retains the pre-edge phase.
        auto set=reset_positive ? gate(gate_kind::and_gate,raw_reset,phase)
                                : gate(gate_kind::nimp_gate,phase,raw_reset);
        auto clear=reset_positive ? gate(gate_kind::nimp_gate,raw_reset,phase)
                                  : gate(gate_kind::nor_gate,phase,raw_reset);
        auto acknowledged=emit_.node(), acknowledged_n=emit_.node();
        emit_.gate(gate_kind::nor_gate,clear,acknowledged_n,acknowledged);
        emit_.gate(gate_kind::nor_gate,set,acknowledged,acknowledged_n);
        auto mismatch=gate(gate_kind::xor_gate,phase,acknowledged);
        // Before the first reset, the underlying physical DFF's initial Q=0
        // is already the visible state. A sticky reset-edge DFF disables that
        // startup path forever after reset; the epoch latch then decides when
        // fresh data becomes visible. No inactive-clock precharge is needed.
        auto seen_reset=emit_.node(); emit_.latch_high(active,seen_reset);
        auto startup=gate(gate_kind::not_gate,seen_reset);
        auto write_phase=gate(gate_kind::or_gate,mismatch,startup);
        auto valid_set=reset_positive ? gate(gate_kind::nimp_gate,write_phase,raw_reset)
                                     : gate(gate_kind::and_gate,write_phase,raw_reset);
        auto valid=emit_.node(), valid_n=emit_.node();
        // A second SR latch remembers validity after the first real clock.
        // Reset clears this storage; releasing reset never restores old data.
        emit_.gate(gate_kind::nor_gate,active,valid_n,valid);
        emit_.gate(gate_kind::nor_gate,valid_set,valid,valid_n);
        groups_.push_back({clock,raw_reset,valid,reset_positive});
        return valid;
    }
};

class pe_emitter
{
    ::phy_engine::netlist::netlist& nl_;
    ::phy_engine::model::node_t* one_{};
public:
    using signal=::phy_engine::model::node_t*;
    std::size_t created{};
    explicit pe_emitter(::phy_engine::netlist::netlist& netlist, signal one=nullptr): nl_(netlist),one_(one) {}
    signal node() { return &::phy_engine::netlist::create_node(nl_); }
    template<class Model>
    void add(Model device, std::initializer_list<signal> pins)
    {
        auto* model=::phy_engine::netlist::add_model(nl_,std::move(device)).mod;
        if(!model || !model->ptr) { throw std::runtime_error("cannot allocate asynchronous-reset bank model"); }
        std::size_t index{};
        for(auto* pin: pins)
        {
            if(!pin || !::phy_engine::netlist::add_to_node(nl_,*model,index++,*pin))
            { throw std::runtime_error("cannot connect asynchronous-reset bank"); }
        }
        ++created;
    }
    void gate(gate_kind kind, signal a, signal b, signal out)
    {
        switch(kind)
        {
            case gate_kind::and_gate: add(::phy_engine::model::AND{}, {a,b,out}); break;
            case gate_kind::not_gate: add(::phy_engine::model::NOT{}, {a,out}); break;
            case gate_kind::nimp_gate: add(::phy_engine::model::NIMP{}, {a,b,out}); break;
            case gate_kind::nor_gate: add(::phy_engine::model::NOR{}, {a,b,out}); break;
            case gate_kind::or_gate: add(::phy_engine::model::OR{}, {a,b,out}); break;
            case gate_kind::xor_gate: add(::phy_engine::model::XOR{}, {a,b,out}); break;
        }
    }
    void toggle(signal clock, signal out)
    {
        if(!one_) { one_=node(); add(::phy_engine::model::INPUT{.outputA=::phy_engine::model::digital_node_statement_t::true_state}, {one_}); }
        add(::phy_engine::model::JKFF{}, {one_,one_,clock,out});
    }
    void latch_high(signal clock,signal out)
    {
        if(!one_) { one_=node(); add(::phy_engine::model::INPUT{.outputA=::phy_engine::model::digital_node_statement_t::true_state}, {one_}); }
        add(::phy_engine::model::DFF{}, {one_,clock,out});
    }
};

class builder
{
    pe_emitter emit_;
    bank_core<pe_emitter::signal,pe_emitter> banks_;
public:
    explicit builder(::phy_engine::netlist::netlist& netlist, pe_emitter::signal one=nullptr): emit_(netlist,one),banks_(emit_) {}
    pe_emitter::signal validity(pe_emitter::signal clock, pe_emitter::signal raw_reset, bool reset_positive)
    { return banks_.validity(clock,raw_reset,reset_positive); }
    std::size_t model_count_added() const noexcept { return emit_.created; }
};
}
