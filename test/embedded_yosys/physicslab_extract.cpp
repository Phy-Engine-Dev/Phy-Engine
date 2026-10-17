#include "../../src/physicslab_extract.h"
#include "mapped_cpu_circuit.h"
#include "kernel/yosys.h"

#include <iostream>
#include <random>
#include <sstream>
#include <stdexcept>

namespace
{
using namespace Yosys;
using Bit=RTLIL::SigBit;

void require(bool ok, char const* message) { if(!ok) { throw std::runtime_error(message); } }

struct Fixture
{
    RTLIL::Design design;
    RTLIL::Module* module=design.addModule(RTLIL::escape_id("top"));
    std::vector<std::string> inputs, outputs;
    Fixture() { module->set_bool_attribute(ID::top); }
    Bit input(std::string name)
    {
        auto* wire=module->addWire(RTLIL::escape_id(name)); wire->port_input=true;
        wire->port_id=static_cast<int>(inputs.size()+outputs.size()+1); inputs.push_back(name);
        return wire;
    }
    void output(std::string name, Bit value)
    {
        auto* wire=module->addWire(RTLIL::escape_id(name)); wire->port_output=true;
        wire->port_id=static_cast<int>(inputs.size()+outputs.size()+1); outputs.push_back(name);
        module->connect(wire,value);
        module->fixup_ports();
    }
    Bit gate(RTLIL::IdString type, std::initializer_list<Bit> inputs)
    {
        auto* cell=module->addCell(NEW_ID,type); auto* value=module->addWire(NEW_ID);
        std::array<RTLIL::IdString,4> ports{ID::A,ID::B,ID::C,ID::D};
        if(type.in(ID($_MUX_),ID($_NMUX_))) { ports[2]=ID::S; }
        unsigned index{}; for(auto bit: inputs) { cell->setPort(ports[index++],bit); }
        cell->setPort(ID::Y,value); return value;
    }
    std::string json()
    {
        module->fixup_ports(); std::ostringstream stream;
        Backend::backend_call(&design,&stream,"<extract-test.json>",std::vector<std::string>{"json"});
        return stream.str();
    }
};

std::vector<std::vector<std::uint64_t>> simulate(Fixture const& fixture, std::string const& json, std::size_t& models)
{
    mapped_cpu_circuit circuit(json,"top"); models=circuit.imported.models;
    std::vector<std::vector<std::uint64_t>> results;
    for(unsigned row{}; row<(1u<<fixture.inputs.size()); ++row)
    {
        for(unsigned i{}; i<fixture.inputs.size(); ++i) { circuit.set(fixture.inputs[i],(row>>i)&1u); }
        circuit.settle(); std::vector<std::uint64_t> values;
        for(auto const& name: fixture.outputs) { values.push_back(circuit.read(name)); }
        results.push_back(std::move(values));
    }
    return results;
}

physicslab_extract_stats check(Fixture& fixture, bool expect_gain)
{
    std::size_t before{},after{};
    auto reference=simulate(fixture,fixture.json(),before);
    auto stats=extract_physicslab_cells(fixture.design);
    Pass::call(&fixture.design,std::vector<std::string>{"opt_clean"});
    Pass::call(&fixture.design,std::vector<std::string>{"check","-assert"});
    auto actual=simulate(fixture,fixture.json(),after);
    require(reference==actual,"extracted physical macro changed the exhaustive binary truth table");
    require(after<=before,"macro packing increased actual imported physical element count");
    if(expect_gain) { require(after<before,"expected physical macro packing did not reduce element count"); }
    std::cout<<"physical models "<<before<<" -> "<<after<<", FA="<<stats.full_adders<<", HA="<<stats.half_adders<<", FS="<<stats.full_subtractors<<", HS="<<stats.half_subtractors<<'\n';
    return stats;
}

void arithmetic_patterns()
{
    for(unsigned phase{}; phase<8; ++phase)
    {
        for(unsigned outputs{}; outputs<3; ++outputs)
        {
            Fixture fixture;
            std::array<Bit,3> in{fixture.input("a"),fixture.input("b"),fixture.input("c")};
            for(unsigned i{}; i<3; ++i) { if(phase&(1u<<i)) { in[i]=fixture.gate(ID($_NOT_),{in[i]}); } }
            auto ab=fixture.gate(ID($_XOR_),{in[0],in[1]});
            auto sum=fixture.gate(ID($_XOR_),{ab,in[2]});
            auto and_ab=fixture.gate(ID($_AND_),{in[0],in[1]});
            auto and_ac=fixture.gate(ID($_AND_),{in[0],in[2]});
            auto and_bc=fixture.gate(ID($_AND_),{in[1],in[2]});
            auto carry=fixture.gate(ID($_OR_),{fixture.gate(ID($_OR_),{and_ab,and_ac}),and_bc});
            if(outputs!=1) { fixture.output("sum",sum); }
            if(outputs!=0) { fixture.output("carry",carry); }
            Pass::call(&fixture.design,std::vector<std::string>{"opt_clean"});
            auto stats=check(fixture,true); require(stats.full_adders+stats.full_subtractors>0,"full adder/parity/majority was not extracted");
        }
    }
    for(unsigned phase{}; phase<4; ++phase)
    {
        Fixture fixture; auto a=fixture.input("a"),b=fixture.input("b");
        if(phase&1u) { a=fixture.gate(ID($_NOT_),{a}); }
        if(phase&2u) { b=fixture.gate(ID($_NOT_),{b}); }
        fixture.output("sum",fixture.gate(ID($_XOR_),{a,b}));
        fixture.output("carry",fixture.gate(ID($_AND_),{a,b}));
        auto stats=check(fixture,true); require(stats.half_adders+stats.half_subtractors>0,"half arithmetic cell was not extracted");
    }
    Fixture shared; auto a=shared.input("a"),b=shared.input("b"),c=shared.input("c");
    auto ab=shared.gate(ID($_XOR_),{a,b}); shared.output("shared_fanout",ab);
    shared.output("sum",shared.gate(ID($_XOR_),{ab,c}));
    auto stats=check(shared,false);
    require(stats.full_adders+stats.full_subtractors==0,"sum-only packing ignored live interior fanout and failed its physical cost guard");

    for(unsigned phase{}; phase<4; ++phase)
    {
        for(bool reuse: {false,true})
        {
            Fixture inverted; auto a=inverted.input("a"),b=inverted.input("b"),c=inverted.input("c");
            if(reuse)
            {
                inverted.output("inverse_a",inverted.gate(ID($_NOT_),{a}));
                inverted.output("inverse_b",inverted.gate(ID($_NOT_),{b}));
                inverted.output("inverse_c",inverted.gate(ID($_NOT_),{c}));
            }
            auto ab=inverted.gate(ID($_XOR_),{a,b});
            auto sum=inverted.gate(ID($_XOR_),{ab,c});
            auto carry=inverted.gate(ID($_OR_),{inverted.gate(ID($_AND_),{a,b}),inverted.gate(ID($_AND_),{ab,c})});
            if(phase&1u) { sum=inverted.gate(ID($_NOT_),{sum}); }
            if(phase&2u) { carry=inverted.gate(ID($_NOT_),{carry}); }
            inverted.output("sum",sum); inverted.output("carry",carry);
            check(inverted,true);
        }
    }
}

void random_fanout_graphs()
{
    for(unsigned seed{}; seed<6; ++seed)
    {
        Fixture fixture; std::mt19937 random(seed+173u); std::vector<Bit> nodes;
        for(unsigned i{}; i<6; ++i) { nodes.push_back(fixture.input("i"+std::to_string(i))); }
        std::array<RTLIL::IdString,12> types{ID($_AND_),ID($_OR_),ID($_XOR_),ID($_XNOR_),ID($_NAND_),ID($_NOR_),ID($_ANDNOT_),ID($_ORNOT_),ID($_MUX_),ID($_AOI3_),ID($_OAI3_),ID($_AOI4_)};
        for(unsigned i{}; i<80; ++i)
        {
            auto type=types[random()%types.size()]; auto a=nodes[random()%nodes.size()],b=nodes[random()%nodes.size()];
            auto c=nodes[random()%nodes.size()],d=nodes[random()%nodes.size()];
            nodes.push_back(type==ID($_AOI4_) ? fixture.gate(type,{a,b,c,d}) : type.in(ID($_MUX_),ID($_AOI3_),ID($_OAI3_)) ? fixture.gate(type,{a,b,c}) : fixture.gate(type,{a,b}));
        }
        for(unsigned i{}; i<12; ++i) { fixture.output("tap"+std::to_string(i),nodes[random()%nodes.size()]); }
        for(unsigned i{}; i<8; ++i)
        {
            auto a=nodes[random()%nodes.size()],b=nodes[random()%nodes.size()],c=nodes[random()%nodes.size()];
            auto ab=fixture.gate(ID($_XOR_),{a,b});
            fixture.output("parity"+std::to_string(i),fixture.gate(ID($_XOR_),{ab,c}));
            auto and_ab=fixture.gate(ID($_AND_),{a,b});
            auto carry=fixture.gate(ID($_OR_),{and_ab,fixture.gate(ID($_AND_),{ab,c})});
            fixture.output("carry"+std::to_string(i),carry);
            if(i&1u) { fixture.output("interior"+std::to_string(i),and_ab); }
        }
        Pass::call(&fixture.design,std::vector<std::string>{"opt_clean"}); check(fixture,true);
    }
}

void clock_cone()
{
    Fixture fixture; auto a=fixture.input("a"),b=fixture.input("b"),c=fixture.input("c");
    auto clock=fixture.gate(ID($_XOR_),{fixture.gate(ID($_XOR_),{a,b}),c});
    auto* ff=fixture.module->addCell(NEW_ID,ID($_DFF_P_)); auto* q=fixture.module->addWire(NEW_ID);
    ff->setPort(ID::C,clock); ff->setPort(ID::D,RTLIL::State::S0); ff->setPort(ID::Q,q); fixture.output("q",q);
    auto stats=extract_physicslab_cells(fixture.design);
    require(stats.full_adders==0 && stats.half_adders==0 && stats.full_subtractors==0 && stats.half_subtractors==0,"physical extraction modified the clock fan-in");
}

void aliases_chains_and_undefined()
{
    Fixture fixture; auto a=fixture.input("a"),b=fixture.input("b"),c=fixture.input("c"),d=fixture.input("d");
    auto parity=[&](Bit a,Bit b,Bit c) { return fixture.gate(ID($_XOR_),{fixture.gate(ID($_XOR_),{a,b}),c}); };
    auto majority=[&](Bit a,Bit b,Bit c) {
        return fixture.gate(ID($_OR_),{fixture.gate(ID($_AND_),{a,b}),fixture.gate(ID($_AND_),{fixture.gate(ID($_XOR_),{a,b}),c})});
    };
    auto p=parity(a,b,c),m=majority(a,b,c);
    fixture.output("sum",p); fixture.output("sum_alias",p);
    fixture.output("duplicate_sum",parity(a,b,c)); fixture.output("carry",m);
    fixture.output("chain",parity(m,a,d)); fixture.output("chain_carry",majority(m,a,d));
    check(fixture,true);
    for(auto state: {RTLIL::State::Sx,RTLIL::State::Sz})
    {
        Fixture unknown; auto a=unknown.input("a"),b=unknown.input("b");
        auto ab=unknown.gate(ID($_XOR_),{a,b}); unknown.output("y",unknown.gate(ID($_XOR_),{ab,Bit(state)}));
        auto stats=extract_physicslab_cells(unknown.design);
        require(stats.full_adders==0 && stats.half_adders==0 && stats.full_subtractors==0 && stats.half_subtractors==0,"extraction crossed an X/Z boundary");
    }
    Fixture undriven; auto ua=undriven.input("a"),ub=undriven.input("b");
    auto* floating=undriven.module->addWire(NEW_ID);
    undriven.output("y",undriven.gate(ID($_XOR_),{undriven.gate(ID($_XOR_),{ua,ub}),Bit(floating)}));
    auto stats=extract_physicslab_cells(undriven.design);
    require(stats.full_adders==0 && stats.half_adders==0 && stats.full_subtractors==0 && stats.half_subtractors==0,"extraction crossed an undriven boundary");
}

void complemented_alias_fanout()
{
    Fixture fixture;
    auto a=fixture.input("a"),b=fixture.input("b"),c=fixture.input("c"),d=fixture.input("d");
    auto gate=[&](char const* name, RTLIL::IdString type, std::initializer_list<Bit> inputs) {
        auto value=fixture.gate(type,inputs);
        fixture.module->rename(value.wire,RTLIL::escape_id(name));
        return value;
    };
    // Stable names make the two-input cut run first. Keeping both sum
    // polarities makes the half-adder's inverted output essential even when
    // subtractor mapping is available.
    auto representative=gate("s0",ID($_XNOR_),{a,b});
    auto positive_sum=gate("q",ID($_XOR_),{a,b});
    auto alias=gate("s1",ID($_NOT_),{positive_sum});
    auto and_ab=gate("ab",ID($_AND_),{a,b});
    fixture.output("sum",gate("t",ID($_XOR_),{representative,c}));
    auto and_ac=gate("ac",ID($_AND_),{a,c});
    auto and_bc=gate("bc",ID($_AND_),{b,c});
    fixture.output("carry",gate("co",ID($_OR_),{gate("middle",ID($_OR_),{and_ab,and_ac}),and_bc}));
    // Packing the first pair creates an inverted half-adder output and an
    // alias. Packing the larger cone then removes its direct consumer. The
    // inverse producer must survive for this separate, alias-only consumer.
    fixture.output("alias_tap",gate("o",ID($_NAND_),{alias,d}));
    auto stats=check(fixture,true);
    require(stats.half_adders>0 && stats.full_adders>0,"alias regression did not exercise the inverted half-adder producer and later full-adder rewrite");
}

void subtraction_patterns()
{
    for(unsigned phase{};phase<8;++phase) for(unsigned pivot{};pivot<3;++pivot) for(unsigned outputs{};outputs<3;++outputs)
    {
        Fixture fixture;
        std::array<Bit,3> in{fixture.input("a"),fixture.input("b"),fixture.input("c")};
        for(unsigned bit{};bit<3;++bit) { if(phase&(1u<<bit)) { in[bit]=fixture.gate(ID($_NOT_),{in[bit]}); } }
        auto sum=fixture.gate(ID($_XOR_),{fixture.gate(ID($_XOR_),{in[0],in[1]}),in[2]});
        auto a=in[pivot],b=in[(pivot+1)%3],c=in[(pivot+2)%3];
        auto ab=fixture.gate(ID($_ANDNOT_),{b,a}),ac=fixture.gate(ID($_ANDNOT_),{c,a}),bc=fixture.gate(ID($_AND_),{b,c});
        auto borrow=fixture.gate(ID($_OR_),{fixture.gate(ID($_OR_),{ab,ac}),bc});
        if(outputs!=1) { fixture.output("difference",sum); }
        if(outputs!=0) { fixture.output("borrow",borrow); }
        Pass::call(&fixture.design,std::vector<std::string>{"opt_clean"});
        auto stats=check(fixture,true);
        if(phase==0 && outputs!=0) { require(stats.full_subtractors>0,"free complemented-operand full subtractor was not selected"); }
    }
    for(unsigned phase{};phase<4;++phase) for(unsigned pivot{};pivot<2;++pivot)
    {
        Fixture fixture; std::array<Bit,2> in{fixture.input("a"),fixture.input("b")};
        for(unsigned bit{};bit<2;++bit) { if(phase&(1u<<bit)) { in[bit]=fixture.gate(ID($_NOT_),{in[bit]}); } }
        fixture.output("difference",fixture.gate(ID($_XOR_),{in[0],in[1]}));
        fixture.output("borrow",fixture.gate(ID($_ANDNOT_),{in[1-pivot],in[pivot]}));
        auto stats=check(fixture,true);
        if(phase==0) { require(stats.half_subtractors>0,"free complemented-operand half subtractor was not selected"); }
    }
}
}

int main()
{
    try
    {
        Yosys::yosys_setup();
        auto log_scope=Yosys::logger().sink_scope(); Yosys::logger().add_sink<Yosys::StderrLogSink>(false);
        auto error_scope=Yosys::logger().error_throw_scope();
        arithmetic_patterns(); subtraction_patterns(); random_fanout_graphs(); clock_cone(); aliases_chains_and_undefined(); complemented_alias_fanout();
        std::cout<<"Post-ABC exact physical macro extraction regression passed\n";
    }
    catch(std::exception const& error) { std::cerr<<error.what()<<'\n'; return 1; }
}
