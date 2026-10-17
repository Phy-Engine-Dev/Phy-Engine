#include <phy_engine/phy_lab_wrapper/pe_to_pl.h>
#include <phy_engine/phy_lab_wrapper/pe_sim.h>

#include <array>
#include <iostream>
#include <stdexcept>

namespace
{
using logic = phy_engine::model::digital_node_statement_t;
void require(bool condition, char const* message)
{
    if(!condition) { throw std::runtime_error(message); }
}

void complementary_flipflops()
{
    using namespace phy_engine::phy_lab_wrapper;
    for(bool jk: {false,true})
    {
        phy_engine::circult native{};
        native.set_analyze_type(phy_engine::analyze_type::TR);
        native.get_analyze_setting().tr.t_step=1e-9;
        native.get_analyze_setting().tr.t_stop=1e-9;
        auto& nl=native.get_netlist();
        auto node=[&] { return &phy_engine::netlist::create_node(nl); };
        auto connect=[&](auto* m,unsigned pin,auto* n) { require(phy_engine::netlist::add_to_node(nl,*m,pin,*n),"connect complementary fixture"); };
        std::array<phy_engine::model::model_base*,4> inputs{};
        std::array<phy_engine::model::node_t*,4> controls{};
        for(unsigned i{}; i<4; ++i)
        { controls[i]=node(); inputs[i]=phy_engine::netlist::add_model(nl,phy_engine::model::INPUT{}).mod; connect(inputs[i],0,controls[i]); }
        // An undriven node is kept connected in the SAV so X is genuinely
        // sampled, rather than silently read as binary zero.
        auto* unknown=node(); auto* unknown_sink=phy_engine::netlist::add_model(nl,phy_engine::model::OUTPUT{}).mod; connect(unknown_sink,0,unknown);
        auto* masked=node(); auto* data=node();
        auto* and_gate=phy_engine::netlist::add_model(nl,phy_engine::model::AND{}).mod;
        connect(and_gate,0,unknown); connect(and_gate,1,controls[1]); connect(and_gate,2,masked);
        auto* or_gate=phy_engine::netlist::add_model(nl,phy_engine::model::OR{}).mod;
        connect(or_gate,0,masked); connect(or_gate,1,controls[0]); connect(or_gate,2,data);
        auto* ff=jk ? phy_engine::netlist::add_model(nl,phy_engine::model::JKFF{}).mod
                    : phy_engine::netlist::add_model(nl,phy_engine::model::DFF{}).mod;
        auto* q=node(); connect(ff,0,data);
        if(jk) { connect(ff,1,controls[3]); connect(ff,2,controls[2]); connect(ff,3,q); }
        else { connect(ff,1,controls[2]); connect(ff,2,q); }
        std::array<phy_engine::model::model_base*,5> outputs{};
        std::array<phy_engine::model::node_t*,5> observed{q,node(),node(),node(),node()};
        for(unsigned i{}; i<5; ++i)
        { outputs[i]=phy_engine::netlist::add_model(nl,phy_engine::model::OUTPUT{}).mod; connect(outputs[i],0,observed[i]); }
        for(unsigned i{1}; i<4; ++i)
        { auto* inv=phy_engine::netlist::add_model(nl,phy_engine::model::NOT{}).mod; connect(inv,0,q); connect(inv,1,observed[i]); }
        auto* tap=phy_engine::netlist::add_model(nl,phy_engine::model::DFF{}).mod;
        connect(tap,0,observed[1]); connect(tap,1,controls[2]); connect(tap,2,observed[4]);
        auto const before_nodes=q->pins.size();
        auto before=pe_to_pl::convert(nl);
        pe_to_pl::options opt{}; opt.use_ff_complementary_outputs=true;
        auto folded=pe_to_pl::convert(nl,opt);
        require(before.ex.elements().size()==folded.ex.elements().size()+3,"complementary FF must remove three explicit inverter elements");
        require(before.warnings.empty() && folded.warnings.empty() && q->pins.size()==before_nodes,"complementary mapping changed source graph or warnings");
        for(unsigned i{1}; i<4; ++i)
        {
            bool found{};
            for(auto const& net:folded.nets)
            { if(net.pe_node==observed[i]) { for(auto const& ep:net.endpoints) { found=found || (ep.element_identifier==folded.element_by_pe_model.at(ff) && ep.pin==1); } } }
            require(found,"complementary net must use physical FF pin 1");
        }
        std::array<experiment,2> saved{experiment::load_from_string(before.ex.dump()),experiment::load_from_string(folded.ex.dump())};
        std::array<pe::circuit,2> circuits{pe::circuit::build_from(saved[0]),pe::circuit::build_from(saved[1])};
        for(auto& c:circuits) { c.set_analyze_type(PHY_ENGINE_ANALYZE_TR); c.set_tr(1e-9,1e-9); c.analyze(); }
        require(native.analyze(),"native complementary reference failed");
        auto phase=[&](std::array<bool,4> values)
        {
            for(unsigned i{}; i<4; ++i)
            {
                require(inputs[i]->ptr->set_attribute(0,{.digital=values[i] ? logic::true_state : logic::false_state,.type=phy_engine::model::variant_type::digital}),"set complementary source input");
                saved[0].get_element(before.element_by_pe_model.at(inputs[i])).data()["Properties"]["开关"]=values[i] ? 1 : 0;
                saved[1].get_element(folded.element_by_pe_model.at(inputs[i])).data()["Properties"]["开关"]=values[i] ? 1 : 0;
            }
            native.digital_clk();
            for(unsigned version{}; version<2; ++version)
            {
                circuits[version].sync_inputs_from_pl(saved[version]); circuits[version].digital_clk();
                for(unsigned i{}; i<5; ++i)
                {
                    auto const& mapping=version ? folded : before;
                    require(circuits[version].logic_state(mapping.element_by_pe_model.at(outputs[i]))==observed[i]->node_information.dn.state,"complementary output/SAV four-state or old-Q mismatch");
                }
            }
        };
        phase({false,false,false,false});
        for(unsigned sample{}; sample<128; ++sample)
        {
            unsigned mode=sample%4;
            std::array<bool,4> values{mode==1 || mode==3,mode==2,false,mode<2};
            phase(values); values[2]=true; phase(values);
        }
        // A NOT used in a derived clock cone must retain its original cell.
        auto* clocked=phy_engine::netlist::add_model(nl,phy_engine::model::DFF{}).mod;
        connect(clocked,0,controls[0]); connect(clocked,1,observed[2]); connect(clocked,2,node());
        require(pe_to_pl::detail::complementary_ff_inverters(nl).size()==2,"derived clock inverter was absorbed");
        auto* conflict=phy_engine::netlist::add_model(nl,phy_engine::model::INPUT{}).mod; connect(conflict,0,observed[1]);
        require(pe_to_pl::detail::complementary_ff_inverters(nl).size()==1,"multiple-driver inverter was absorbed");
        observed[3]->num_of_analog_node=1;
        require(pe_to_pl::detail::complementary_ff_inverters(nl).empty(),"analog inverter was absorbed");
        observed[3]->num_of_analog_node=0;
    }
}

void roundtrip()
{
    using namespace phy_engine::phy_lab_wrapper;
    phy_engine::netlist::netlist nl{};
    std::array<phy_engine::model::node_t*, 4> wires{};
    for(auto& node: wires) { node = &phy_engine::netlist::create_node(nl); }
    std::array<phy_engine::model::model_base*, 3> controls{};
    for(unsigned i{}; i < 3; ++i)
    {
        controls[i] = phy_engine::netlist::add_model(nl, phy_engine::model::INPUT{.outputA = logic::false_state}).mod;
        require(phy_engine::netlist::add_to_node(nl, *controls[i], 0, *wires[i]), "connect control");
    }
    auto* jk = phy_engine::netlist::add_model(nl, phy_engine::model::JKFF{}).mod;
    for(unsigned i{}; i < 4; ++i) { require(phy_engine::netlist::add_to_node(nl, *jk, i, *wires[i]), "connect JK"); }
    auto* out = phy_engine::netlist::add_model(nl, phy_engine::model::OUTPUT{}).mod;
    require(phy_engine::netlist::add_to_node(nl, *out, 0, *wires[3]), "connect Q");
    auto* byte_input = phy_engine::netlist::add_model(nl, phy_engine::model::EIGHT_BIT_INPUT{.value = 0xa5}).mod;
    auto* byte_display = phy_engine::netlist::add_model(nl, phy_engine::model::EIGHT_BIT_DISPLAY{}).mod;
    for(unsigned pin{}; pin < 8; ++pin)
    {
        auto& node = phy_engine::netlist::create_node(nl);
        require(phy_engine::netlist::add_to_node(nl, *byte_input, pin, node) &&
                phy_engine::netlist::add_to_node(nl, *byte_display, pin, node), "connect byte bus");
    }
    auto exported = pe_to_pl::convert(nl);
    require(exported.warnings.empty() && exported.ex.elements().size() == 7, "unexpected physical mapping area/warning");
    auto const jk_id = exported.element_by_pe_model.at(jk);
    auto const q_id = exported.element_by_pe_model.at(out);
    auto const byte_id = exported.element_by_pe_model.at(byte_input);
    auto const display_id = exported.element_by_pe_model.at(byte_display);
    require(exported.ex.get_element(display_id).data()["ModelID"] == "Eight Bit Display", "invalid display model ID");
    require(exported.ex.get_element(byte_id).data()["Properties"]["十进制"] == 165.0, "byte initial value not exported");
    // Assert the exporter contract independently of the reverse adapter's mapping.
    std::array<int, 4> const pl_pins{2, 3, 4, 0};
    for(unsigned pin{}; pin < 4; ++pin)
    {
        bool found{};
        for(auto const& net: exported.nets)
        {
            if(net.pe_node != wires[pin]) { continue; }
            for(auto const& endpoint: net.endpoints)
            {
                if(endpoint.element_identifier == jk_id && endpoint.pin == pl_pins[pin]) { found = true; }
            }
        }
        require(found, "JK exporter pin mapping differs from PhysicsLab schema");
    }
    auto const nq_id = exported.ex.add_circuit_element("Logic Output", position{});
    exported.ex.connect(jk_id, 1, nq_id, 0);
    auto ex = experiment::load_from_string(exported.ex.dump());
    auto c = pe::circuit::build_from(ex);
    c.set_analyze_type(PHY_ENGINE_ANALYZE_TR);
    c.set_tr(1e-9, 1e-9);
    c.analyze();
    auto settle = [&] {
        c.sync_inputs_from_pl(ex);
        c.digital_clk();
        c.write_back_to_pl(ex, c.sample_now());
    };
    settle();
    require(ex.get_element(display_id).data()["Statistics"]["十进制"] == 165, "byte initial value not simulated");
    bool expected{};
    for(unsigned sample{}; sample < 128; ++sample)
    {
        bool const j = (sample & 1u) != 0, k = (sample & 2u) != 0;
        for(unsigned pin{}; pin < 3; ++pin)
        {
            auto const id = exported.element_by_pe_model.at(controls[pin]);
            ex.get_element(id).data()["Properties"]["开关"] = pin == 0 ? j : pin == 1 ? k : false;
        }
        settle();
        require((ex.get_element(q_id).data()["Properties"]["状态"] != 0) == expected, "JK changed without clock edge");
        if(j && k) { expected = !expected; }
        else if(j || k) { expected = j; }
        ex.get_element(exported.element_by_pe_model.at(controls[2])).data()["Properties"]["开关"] = 1;
        settle();
        require((ex.get_element(q_id).data()["Properties"]["状态"] != 0) == expected, "JK hold/set/reset/toggle mismatch after SAV roundtrip");
        require((ex.get_element(nq_id).data()["Properties"]["状态"] != 0) != expected, "JK complementary output mismatch");
    }
    for(unsigned value{}; value < 256; ++value)
    {
        ex.get_element(byte_id).data()["Properties"]["十进制"] = value;
        settle();
        auto const& statistics = ex.get_element(display_id).data()["Statistics"];
        require(statistics["十进制"] == value, "byte bus value reversed or dropped");
        for(unsigned bit{}; bit < 8; ++bit)
        {
            require((statistics[std::to_string(bit)] != 0) == (((value >> bit) & 1u) != 0), "byte display bit numbering changed");
        }
    }
    // Old saves remain readable after canonicalizing the ModelID.
    ex.get_element(display_id).data()["ModelID"] = "8bit Display";
    auto legacy = pe::circuit::build_from(ex);
    legacy.set_analyze_type(PHY_ENGINE_ANALYZE_TR);
    legacy.set_tr(1e-9, 1e-9);
    legacy.analyze();
    legacy.digital_clk();
    legacy.write_back_to_pl(ex, legacy.sample_now());
    require(ex.get_element(display_id).data()["Statistics"]["十进制"] == 255, "legacy byte display alias failed");
}

void byte_cold_start()
{
    using namespace phy_engine::phy_lab_wrapper;
    for(unsigned value{}; value < 256; ++value)
    {
        auto ex = experiment::create(experiment_type::circuit);
        auto const input = ex.add_circuit_element("8bit Input", position{});
        auto const output = ex.add_circuit_element("Eight Bit Display", position{});
        ex.get_element(input).data()["Properties"]["十进制"] = value;
        for(unsigned pin{}; pin < 8; ++pin) { ex.connect(input, pin, output, pin); }
        auto circuit = pe::circuit::build_from(ex);
        circuit.set_analyze_type(PHY_ENGINE_ANALYZE_TR);
        circuit.set_tr(1e-9, 1e-9);
        circuit.analyze();
        circuit.digital_clk();
        circuit.write_back_to_pl(ex, circuit.sample_now());
        require(ex.get_element(output).data()["Statistics"]["十进制"] == value, "byte input cold-start mismatch");
    }
}

void full_adder_unused_output()
{
    using namespace phy_engine::phy_lab_wrapper;
    for(unsigned selected{}; selected < 2; ++selected)
    {
        auto ex = experiment::create(experiment_type::circuit);
        auto const adder = ex.add_circuit_element("Full Adder", position{});
        auto const output = ex.add_circuit_element("Logic Output", position{});
        std::array<std::string, 3> inputs{};
        std::array<int, 3> const pins{4, 2, 3};
        for(unsigned i{}; i < 3; ++i)
        {
            inputs[i] = ex.add_circuit_element("Logic Input", position{});
            ex.connect(inputs[i], 0, adder, pins[i]);
        }
        ex.connect(adder, static_cast<int>(selected), output, 0);
        auto circuit = pe::circuit::build_from(ex);
        circuit.set_analyze_type(PHY_ENGINE_ANALYZE_TR);
        circuit.set_tr(1e-9, 1e-9);
        circuit.analyze();
        for(unsigned sample{}; sample < 8; ++sample)
        {
            unsigned sum{};
            for(unsigned i{}; i < 3; ++i)
            {
                unsigned const bit = (sample >> i) & 1u; sum += bit;
                ex.get_element(inputs[i]).data()["Properties"]["开关"] = bit;
            }
            circuit.sync_inputs_from_pl(ex); circuit.digital_clk();
            circuit.write_back_to_pl(ex, circuit.sample_now());
            bool const actual = ex.get_element(output).data()["Properties"].value("状态", 0.0) != 0.0;
            require(actual == (selected == 0 ? (sum&1u) != 0 : sum >= 2u), "physical full adder ignored a connected output");
        }
    }
}

void half_adder_outputs()
{
    using namespace phy_engine::phy_lab_wrapper;
    for(unsigned selected{}; selected<3; ++selected)
    {
        phy_engine::netlist::netlist nl{};
        auto* adder=phy_engine::netlist::add_model(nl,phy_engine::model::HALF_ADDER{}).mod;
        std::array<phy_engine::model::model_base*,2> inputs{};
        std::array<phy_engine::model::model_base*,2> outputs{};
        for(unsigned pin{}; pin<2; ++pin)
        {
            inputs[pin]=phy_engine::netlist::add_model(nl,phy_engine::model::INPUT{}).mod;
            auto& wire=phy_engine::netlist::create_node(nl);
            require(phy_engine::netlist::add_to_node(nl,*inputs[pin],0,wire) && phy_engine::netlist::add_to_node(nl,*adder,pin,wire),"connect half adder input");
            if(selected!=2 && selected!=pin) { continue; }
            outputs[pin]=phy_engine::netlist::add_model(nl,phy_engine::model::OUTPUT{}).mod;
            auto& output=phy_engine::netlist::create_node(nl);
            require(phy_engine::netlist::add_to_node(nl,*outputs[pin],0,output) && phy_engine::netlist::add_to_node(nl,*adder,2+pin,output),"connect half adder output");
        }
        auto exported=pe_to_pl::convert(nl);
        auto ex=experiment::load_from_string(exported.ex.dump());
        auto circuit=pe::circuit::build_from(ex); circuit.set_analyze_type(PHY_ENGINE_ANALYZE_TR); circuit.set_tr(1e-9,1e-9); circuit.analyze();
        for(unsigned row{}; row<4; ++row)
        {
            for(unsigned pin{}; pin<2; ++pin) { ex.get_element(exported.element_by_pe_model.at(inputs[pin])).data()["Properties"]["开关"]=(row>>pin)&1u; }
            circuit.sync_inputs_from_pl(ex); circuit.digital_clk(); circuit.write_back_to_pl(ex,circuit.sample_now());
            for(unsigned pin{}; pin<2; ++pin)
            {
                if(!outputs[pin]) { continue; }
                bool const actual=ex.get_element(exported.element_by_pe_model.at(outputs[pin])).data()["Properties"].value("状态",0.0)!=0.0;
                require(actual==(pin==0 ? ((row&1u)!=((row>>1u)&1u)) : row==3),"half adder optional-output SAV roundtrip mismatch");
            }
        }
    }
}
}

int main()
{
    try { complementary_flipflops(); roundtrip(); byte_cold_start(); full_adder_unused_output(); half_adder_outputs(); std::cout << "Physical complementary FF, JK, adders and byte-I/O SAV roundtrip passed\n"; }
    catch(std::exception const& error) { std::cerr << error.what() << '\n'; return 1; }
}
