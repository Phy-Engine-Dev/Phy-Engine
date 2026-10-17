#include <phy_engine/phy_lab_wrapper/pe_to_pl.h>
#include <phy_engine/phy_lab_wrapper/pe_sim.h>
#include <phy_engine/model/models/digital/combinational/d_ff_arstn.h>
#include <phy_engine/model/models/digital/combinational/d_ff.h>

#include <algorithm>
#include <array>
#include <iostream>
#include <random>
#include <stdexcept>

namespace
{
using namespace phy_engine::phy_lab_wrapper;
using logic=phy_engine::model::digital_node_statement_t;
void require(bool value,char const* message) { if(!value) { throw std::runtime_error(message); } }

void shuffled_native_export(unsigned seed,unsigned startup_mode)
{
    phy_engine::circult native{};
    native.set_analyze_type(phy_engine::analyze_type::TR);
    native.get_analyze_setting().tr.t_step=1e-9;
    native.get_analyze_setting().tr.t_stop=1e-9;
    auto& nl=native.get_netlist();
    std::array<phy_engine::model::node_t*,7> nodes{};
    std::array<unsigned,7> allocation{0,1,2,3,4,5,6};
    std::mt19937 random(seed); std::shuffle(allocation.begin(),allocation.end(),random);
    for(auto i:allocation) { nodes[i]=&phy_engine::netlist::create_node(nl); }
    std::array<phy_engine::model::model_base*,3> input{};
    for(unsigned i{};i<3;++i)
    {
        input[i]=phy_engine::netlist::add_model(nl,phy_engine::model::INPUT{.outputA=i==2 || startup_mode==2 ? logic::true_state : logic::false_state}).mod;
        require(phy_engine::netlist::add_to_node(nl,*input[i],0,*nodes[i]),"connect native controls");
    }
    std::array<phy_engine::model::model_base*,2> ff{},output{};
    for(unsigned i{};i<2;++i)
    {
        ff[i]=phy_engine::netlist::add_model(nl,phy_engine::model::DFF_ARSTN{.reset_value=i ? logic::true_state : logic::false_state}).mod;
        std::array<unsigned,4> pins{0,1,2,3+i};
        for(unsigned p{};p<4;++p) { require(phy_engine::netlist::add_to_node(nl,*ff[i],p,*nodes[pins[p]]),"connect native reset flipflop"); }
        output[i]=phy_engine::netlist::add_model(nl,phy_engine::model::OUTPUT{}).mod;
        require(phy_engine::netlist::add_to_node(nl,*output[i],0,*nodes[3+i]),"connect native output");
    }
    std::array<phy_engine::model::model_base*,2> tap_output{};
    for(unsigned i{};i<2;++i)
    {
        auto* tap=phy_engine::netlist::add_model(nl,phy_engine::model::DFF{}).mod;
        require(phy_engine::netlist::add_to_node(nl,*tap,0,*nodes[3+i]) &&
                phy_engine::netlist::add_to_node(nl,*tap,1,*nodes[1]) &&
                phy_engine::netlist::add_to_node(nl,*tap,2,*nodes[5+i]),"connect ordinary sampling flipflop");
        tap_output[i]=phy_engine::netlist::add_model(nl,phy_engine::model::OUTPUT{}).mod;
        require(phy_engine::netlist::add_to_node(nl,*tap_output[i],0,*nodes[5+i]),"connect ordinary sampling output");
    }
    auto exported=pe_to_pl::convert(nl);
    require(exported.element_by_pe_model.size()==11,"native model metadata changed");
    require(ff[0]->ptr->get_attribute(0).digital==logic::false_state && ff[1]->ptr->get_attribute(0).digital==logic::true_state,"export mutated native state");
    for(auto* node:nodes)
    {
        auto found=std::find_if(exported.nets.begin(),exported.nets.end(),[&](auto const& net){return net.pe_node==node;});
        require(found!=exported.nets.end(),"original node pointer omitted by expansion");
    }
    // Reorder all physical models independently of the PE allocation order.
    // This also changes the order in which the reverse adapter creates nodes.
    auto document=exported.ex.to_plsav_json();
    auto status=json::parse(document["Experiment"]["StatusSave"].get<std::string>());
    auto& elements=status["Elements"].get_ref<json::array_t&>();
    std::shuffle(elements.begin(),elements.end(),random);
    auto& wires=status["Wires"].get_ref<json::array_t&>();
    std::shuffle(wires.begin(),wires.end(),random);
    document["Experiment"]["StatusSave"]=status.dump();
    auto ex=experiment::load_from_string(document.dump());
    auto circuit=pe::circuit::build_from(ex);
    circuit.set_analyze_type(PHY_ENGINE_ANALYZE_TR); circuit.set_tr(1e-9,1e-9); circuit.analyze();
    require(native.analyze(),"native async reference analysis failed");
    bool previous_clock=false;
    std::array<bool,2> expected{};
    std::array<bool,2> tap_expected{};
    std::array<bool,2> tap_defined{};
    unsigned phase_index{};
    auto phase=[&](bool data,bool clock,bool reset_n)
    {
        std::array<bool,3> controls{data,clock,reset_n};
        for(unsigned i{};i<3;++i)
        {
            ex.get_element(exported.element_by_pe_model.at(input[i])).data()["Properties"]["开关"]=controls[i] ? 1 : 0;
            require(input[i]->ptr->set_attribute(0,{.digital=controls[i] ? logic::true_state : logic::false_state,.type=phy_engine::model::variant_type::digital}),"update native reference control");
        }
        native.digital_clk();
        circuit.sync_inputs_from_pl(ex); circuit.digital_clk(); circuit.write_back_to_pl(ex,circuit.sample_now());
        for(unsigned i{};i<2;++i)
        {
            if(!previous_clock && clock) { tap_expected[i]=expected[i]; }
            if(!reset_n) { expected[i]=i!=0; }
            else if(!previous_clock && clock) { expected[i]=data; }
            auto state=circuit.logic_state(exported.element_by_pe_model.at(output[i]));
            require(state==nodes[3+i]->node_information.dn.state,"native/SAV asynchronous output states differ");
            require(state==logic::false_state || state==logic::true_state,"asynchronous output contains X/Z");
            bool actual=state==logic::true_state;
            if(actual!=expected[i])
            { throw std::runtime_error("native async SAV seed="+std::to_string(seed)+" phase="+std::to_string(phase_index)+" startup="+std::to_string(startup_mode)+" clock="+std::to_string(clock)+" reset_n="+std::to_string(reset_n)+" output="+std::to_string(i)); }
            auto tap_state=circuit.logic_state(exported.element_by_pe_model.at(tap_output[i]));
            if(tap_state!=nodes[5+i]->node_information.dn.state)
            { throw std::runtime_error("native/SAV ordinary state differs seed="+std::to_string(seed)+" phase="+std::to_string(phase_index)+" startup="+std::to_string(startup_mode)+" output="+std::to_string(i)+" native="+std::to_string(static_cast<unsigned>(nodes[5+i]->node_information.dn.state))+" SAV="+std::to_string(static_cast<unsigned>(tap_state))); }
            if(tap_state!=logic::false_state && tap_state!=logic::true_state)
            {
                // With CLK initially high, the native primitive also samples
                // the initially unpublished Q pin. Preserve that X exactly;
                // all later edges after known Q must produce binary data.
                require(startup_mode==2 && !tap_defined[i] && tap_state==logic::indeterminate_state,"ordinary sampling output unexpectedly contains X/Z");
                continue;
            }
            tap_defined[i]=true;
            bool tap=tap_state==logic::true_state;
            if(tap!=tap_expected[i])
            { throw std::runtime_error("native async-to-ordinary NBA seed="+std::to_string(seed)+" phase="+std::to_string(phase_index)+" startup="+std::to_string(startup_mode)+" previous_clock="+std::to_string(previous_clock)+" clock="+std::to_string(clock)+" reset_n="+std::to_string(reset_n)+" output="+std::to_string(i)+" expected="+std::to_string(tap_expected[i])+" actual="+std::to_string(tap)); }
        }
        previous_clock=clock;
        ++phase_index;
    };
    if(startup_mode)
    {
        // The first real edge must store known data even if no reset has ever
        // initialized the epoch ACK latch. Initial Q itself is not observed.
        native.digital_clk();
        circuit.sync_inputs_from_pl(ex); circuit.digital_clk();
        phase(true,true,true);
        if(startup_mode==2) { phase(false,true,true); }
    }
    else
    {
        phase(false,false,false); // A real initial reset defines both SR latches.
        phase(true,false,true); // Release without an edge must retain reset values.
        phase(true,true,true);
        phase(false,true,false); // Asynchronous assertion while the clock is high.
        phase(false,true,true); // No stale pre-reset Q may reappear on release.
    }
    for(unsigned transition{};transition<512;++transition)
    { auto bits=random(); phase((bits&1)!=0,(bits&2)!=0,(bits&4)!=0); }
}
}
int main()
{
    try
    {
        for(unsigned seed{};seed<64;++seed)
        { for(unsigned startup{};startup<3;++startup) { shuffled_native_export(seed,startup); } }
        std::cout<<"Native async-reset immutable export and shuffled SAV roundtrip passed 192 orders / 98816 phases, including cold-low/cold-high startup and ordinary-FF old-Q sampling\n";
    }
    catch(std::exception const& error) { std::cerr<<error.what()<<'\n'; return 1; }
}
