#include "../../src/yosys_netlist.h"

#include <phy_engine/phy_engine.h>
#include <phy_engine/phy_lab_wrapper/utility/json.hpp>

#include <array>
#include <iostream>
#include <stdexcept>
#include <string>
#include <unordered_map>

namespace
{
using json = nlohmann::ordered_json;
using logic = phy_engine::model::digital_node_statement_t;

void require(bool condition, std::string const& message)
{
    if(!condition) { throw std::runtime_error(message); }
}

struct circuit
{
    phy_engine::circult c{};
    yosys_netlist_result imported{};
    std::unordered_map<std::string, phy_engine::model::model_base*> inputs{};
    std::unordered_map<std::string, phy_engine::model::node_t*> nodes{};

    void load(json const& source, std::unordered_map<std::string, bool> const& initial = {})
    {
        c.set_analyze_type(phy_engine::analyze_type::TR);
        c.get_analyze_setting().tr.t_step = 1e-9;
        c.get_analyze_setting().tr.t_stop = 1e-9;
        auto& nl = c.get_netlist();
        imported = import_yosys_netlist(nl, source.dump(), "top");
        for(auto const& port: imported.ports)
        {
            nodes.emplace(port.name, port.node);
            if(port.direction != yosys_port_direction::input) { continue; }
            bool const value = initial.contains(port.name) && initial.at(port.name);
            auto [model, pos] = phy_engine::netlist::add_model(nl, phy_engine::model::INPUT{.outputA = value ? logic::true_state : logic::false_state});
            (void)pos;
            require(model != nullptr && phy_engine::netlist::add_to_node(nl, *model, 0, *port.node), "cannot connect test input");
            inputs.emplace(port.name, model);
        }
        require(c.analyze(), "analyze failed");
        c.digital_clk();
    }

    void set(std::string const& name, bool value)
    {
        phy_engine::model::variant attribute{};
        attribute.type = phy_engine::model::variant_type::digital;
        attribute.digital = value ? logic::true_state : logic::false_state;
        require(inputs.at(name)->ptr->set_attribute(0, attribute), "cannot set input");
    }

    bool read(std::string const& name) const
    {
        auto const value = nodes.at(name)->node_information.dn.state;
        require(value == logic::false_state || value == logic::true_state, "nonbinary " + name);
        return value == logic::true_state;
    }
};

json ff_fixture(std::string const& type)
{
    auto source = json::parse(R"({"modules":{"top":{"ports":{
      "clk":{"direction":"input","bits":[2]},
      "d":{"direction":"input","bits":[3]},
      "en":{"direction":"input","bits":[4]},
      "rst":{"direction":"input","bits":[5]},
      "q":{"direction":"output","bits":[6]}},
      "netnames":{"q":{"bits":[6],"attributes":{"init":"0"}}},
      "cells":{"ff":{"type":"TYPE","connections":{"C":[2],"D":[3],"E":[4],"R":[5],"Q":[6]}}}}}})");
    source["modules"]["top"]["cells"]["ff"]["type"] = type;
    return source;
}

void enabled_flip_flops()
{
    for(auto const& family: {std::string("DFFE"), std::string("SDFFE"), std::string("SDFFCE")})
    {
        for(bool positive_clock: {false, true})
        {
            for(bool positive_enable: {false, true})
            {
                for(bool positive_reset: {false, true})
                {
                    for(bool reset_value: {false, true})
                    {
                        std::string code(1, positive_clock ? 'P' : 'N');
                        if(family != "DFFE")
                        {
                            code += positive_reset ? 'P' : 'N';
                            code += reset_value ? '1' : '0';
                        }
                        code += positive_enable ? 'P' : 'N';
                        auto const type = "$_" + family + "_" + code + "_";
                        auto source = ff_fixture(type);
                        circuit test{};
                        bool const idle_clock = !positive_clock;
                        test.load(source, {{"clk", idle_clock}, {"en", !positive_enable}, {"rst", !positive_reset}});
                        bool expected{};
                        require(!test.read("q"), type + " initial state");
                        if(family == "DFFE")
                        {
                            auto const inversions = static_cast<std::size_t>(!positive_clock) + static_cast<std::size_t>(!positive_enable);
                            require(test.imported.models == 3u + inversions, type + " must use three base PL cells");
                        }
                        for(unsigned sample{}; sample < 32u; ++sample)
                        {
                            bool const d = (sample & 1u) != 0;
                            bool const enable_level = (sample & 2u) != 0;
                            bool const reset_level = (sample & 4u) != 0;
                            bool const enable = enable_level == positive_enable;
                            bool const reset = reset_level == positive_reset;
                            test.set("clk", idle_clock);
                            test.set("d", d);
                            test.set("en", enable_level);
                            test.set("rst", reset_level);
                            test.c.digital_clk();
                            require(test.read("q") == expected, type + " changed without active clock edge");
                            if(family == "DFFE") { if(enable) { expected = d; } }
                            else if(family == "SDFFE")
                            {
                                if(reset) { expected = reset_value; }
                                else if(enable) { expected = d; }
                            }
                            else if(enable) { expected = reset ? reset_value : d; }
                            test.set("clk", !idle_clock);
                            test.c.digital_clk();
                            require(test.read("q") == expected, type + " hold/reset/enable mismatch at " + std::to_string(sample));
                        }
                    }
                }
            }
        }
    }
}

void old_state_swap()
{
    auto source = json::parse(R"({"modules":{"top":{"ports":{
      "clk":{"direction":"input","bits":[2]},
      "a":{"direction":"output","bits":[3]},"b":{"direction":"output","bits":[4]}},
      "netnames":{"a":{"bits":[3],"attributes":{"init":"1"}},"b":{"bits":[4],"attributes":{"init":"0"}}},
      "cells":{"fa":{"type":"$_DFF_P_","connections":{"C":[2],"D":[4],"Q":[3]}},
      "fb":{"type":"$_DFF_P_","connections":{"C":[2],"D":[3],"Q":[4]}}}}}})");
    circuit test{};
    test.load(source);
    require(test.imported.models == 2, "swap must use exactly two flip-flops with no hardware sampling buffers");
    for(unsigned cycle{}; cycle < 8; ++cycle)
    {
        test.set("clk", false);
        test.c.digital_clk();
        test.set("clk", true);
        test.c.digital_clk();
        require(test.read("a") == ((cycle & 1u) != 0) && test.read("b") == ((cycle & 1u) == 0), "register swap read new state");
    }
}

logic jk_transition(logic j, logic k, logic q)
{
    phy_engine::model::JKFF ff{.q=q};
    std::array<phy_engine::model::node_t,4> nodes{};
    nodes[0].node_information.dn.state=j;
    nodes[1].node_information.dn.state=k;
    nodes[2].node_information.dn.state=logic::true_state;
    for(unsigned pin{};pin<4;++pin) { ff.pins[pin].nodes=&nodes[pin]; }
    phy_engine::digital::digital_node_update_table table{};
    phy_engine::model::update_digital_clk_define(phy_engine::model::model_reserve_type_t<phy_engine::model::JKFF>{},
        ff,table,0,phy_engine::model::digital_update_method_t::update_table);
    return ff.q;
}

void synchronous_reset_four_state_equivalence()
{
    constexpr std::array<logic,4> states{logic::false_state,logic::true_state,
        logic::indeterminate_state,logic::high_impedence_state};
    for(bool reset_priority:{false,true})
    {
        for(bool reset_one:{false,true})
        {
            for(auto enable:states) for(auto reset:states) for(auto data:states) for(auto old_q:states)
            {
                logic old_j{},old_k{};
                if(reset_priority)
                {
                    old_j=enable&data; old_k=enable&~data;
                    if(reset_one) { old_j=reset|old_j; old_k=old_k&~reset; }
                    else { old_j=old_j&~reset; old_k=reset|old_k; }
                }
                else
                {
                    auto const reset_data=reset_one ? data|reset : data&~reset;
                    old_j=enable&reset_data; old_k=enable&~reset_data;
                }
                auto const data_enable=enable&~reset;
                auto const active=reset_priority ? reset|enable : enable;
                auto new_j=reset_one ? logic::false_state : data_enable&data;
                auto new_k=reset_one ? data_enable&~data : logic::false_state;
                if(reset_one) { new_j=active&~new_k; }
                else { new_k=active&~new_j; }
                require(jk_transition(old_j,old_k,old_q)==jk_transition(new_j,new_k,old_q),
                    "shared synchronous reset controls changed a four-state JK transition");
            }
        }
    }
}

json bank_fixture(std::string const& type, bool feed_old_q)
{
    constexpr unsigned width=16;
    auto source=json::parse(R"({"modules":{"top":{"ports":{
        "clk":{"direction":"input","bits":[2]},"en":{"direction":"input","bits":[3]},
        "rst":{"direction":"input","bits":[4]},"d":{"direction":"input","bits":[]},
        "q":{"direction":"output","bits":[]}},"netnames":{},"cells":{}}}})");
    auto& module=source["modules"]["top"];
    for(unsigned bit{};bit<width;++bit)
    {
        module["ports"]["d"]["bits"].push_back(5+bit);
        module["ports"]["q"]["bits"].push_back(5+width+bit);
        auto const data=feed_old_q ? 5+width+(bit+1)%width : 5+bit;
        module["cells"]["ff"+std::to_string(bit)]={{"type",type},{"connections",{
            {"C",json::array({2})},{"E",json::array({3})},{"R",json::array({4})},
            {"D",json::array({data})},{"Q",json::array({5+width+bit})}}}};
    }
    module["netnames"]["q"]={{"bits",module["ports"]["q"]["bits"]},
        {"attributes",{{"init",feed_old_q ? "0000000000000001" : "0000000000000000"}}}};
    return source;
}

void synchronous_reset_shared_banks()
{
    constexpr unsigned width=16;
    for(auto const& family:{std::string("SDFFE"),std::string("SDFFCE")})
    {
        for(bool positive_clock:{false,true}) for(bool positive_enable:{false,true})
        for(bool positive_reset:{false,true}) for(bool reset_one:{false,true})
        {
            std::string code{positive_clock ? 'P' : 'N',positive_reset ? 'P' : 'N',
                reset_one ? '1' : '0',positive_enable ? 'P' : 'N'};
            auto const type="$_"+family+"_"+code+"_";
            circuit test{};
            test.load(bank_fixture(type,false),{{"clk",!positive_clock},{"en",!positive_enable},{"rst",!positive_reset}});
            auto const polarity_gates=static_cast<unsigned>(!positive_clock)+static_cast<unsigned>(!positive_enable)+static_cast<unsigned>(!positive_reset);
            auto const shared_controls=family=="SDFFE" ? 2u : 1u;
            require(test.imported.models==3u*width+shared_controls+polarity_gates,
                type+" did not share the synchronous reset/enable control gates");
            std::array<bool,width> expected{};
            for(unsigned sample{};sample<32;++sample)
            {
                bool const enable_level=sample&1u,reset_level=sample&2u;
                bool const enable=enable_level==positive_enable,reset=reset_level==positive_reset;
                test.set("clk",!positive_clock); test.set("en",enable_level); test.set("rst",reset_level);
                for(unsigned bit{};bit<width;++bit) { test.set("d["+std::to_string(bit)+"]",((sample*13u+bit*7u)>>(bit%5u))&1u); }
                test.c.digital_clk();
                for(unsigned bit{};bit<width;++bit) { require(test.read("q["+std::to_string(bit)+"]")==expected[bit],type+" changed without its active edge"); }
                test.set("clk",positive_clock); test.c.digital_clk();
                for(unsigned bit{};bit<width;++bit)
                {
                    bool const data=((sample*13u+bit*7u)>>(bit%5u))&1u;
                    if(family=="SDFFE" && reset) { expected[bit]=reset_one; }
                    else if(enable) { expected[bit]=reset ? reset_one : data; }
                    require(test.read("q["+std::to_string(bit)+"]")==expected[bit],type+" shared-bank priority/data mismatch");
                }
            }
        }
        circuit ring{}; ring.load(bank_fixture("$_"+family+"_PP0P_",true));
        std::array<bool,width> expected{}; expected[0]=true;
        for(unsigned cycle{};cycle<32;++cycle)
        {
            bool const enable=cycle%3!=0,reset=cycle==17;
            ring.set("clk",false); ring.set("en",enable); ring.set("rst",reset); ring.c.digital_clk();
            auto const old=expected;
            for(unsigned bit{};bit<width;++bit)
            {
                if(family=="SDFFE" && reset) { expected[bit]=false; }
                else if(enable) { expected[bit]=reset ? false : old[(bit+1)%width]; }
            }
            ring.set("clk",true); ring.c.digital_clk();
            for(unsigned bit{};bit<width;++bit) { require(ring.read("q["+std::to_string(bit)+"]")==expected[bit],family+" shared-bank captured a new Q instead of old Q"); }
        }
    }
}

void exact_explicit_gate_reuse()
{
    for(bool ff_first:{false,true})
    {
        auto source=json::parse(R"({"modules":{"top":{"ports":{
            "clk":{"direction":"input","bits":[2]},"d":{"direction":"input","bits":[3]},
            "en":{"direction":"input","bits":[4]},"q":{"direction":"output","bits":[6]},
            "clockbar":{"direction":"output","bits":[7]},"enablebar":{"direction":"output","bits":[8]},
            "j":{"direction":"output","bits":[9]}},"cells":{}}}})");
        auto& cells=source["modules"]["top"]["cells"];
        auto const ff=json{{"type","$_DFFE_NN_"},{"connections",{
            {"C",json::array({2})},{"D",json::array({3})},{"E",json::array({4})},{"Q",json::array({6})}}}};
        if(ff_first) { cells["ff"]=ff; }
        cells["clock_inverse"]={{"type","$_NOT_"},{"connections",{{"A",json::array({2})},{"Y",json::array({7})}}}};
        cells["enable_inverse"]={{"type","$_NOT_"},{"connections",{{"A",json::array({4})},{"Y",json::array({8})}}}};
        cells["j_gate"]={{"type","$_AND_"},{"connections",{{"A",json::array({3})},{"B",json::array({8})},{"Y",json::array({9})}}}};
        if(!ff_first) { cells["ff"]=ff; }
        circuit test{}; test.load(source,{{"clk",true},{"en",true}});
        require(test.imported.models==5,"exact explicit gate reuse must remove three generated DFFE_NN gates");
        bool expected{};
        for(unsigned sample{};sample<32;++sample)
        {
            bool const data=sample&1u,enable_level=sample&2u;
            test.set("clk",true); test.set("d",data); test.set("en",enable_level); test.c.digital_clk();
            require(!test.read("clockbar") && test.read("enablebar")==!enable_level &&
                    test.read("j")==(!enable_level&&data) && test.read("q")==expected,"explicit shared gates changed data/hold truth");
            test.set("clk",false); test.c.digital_clk();
            if(!enable_level) { expected=data; }
            require(test.read("q")==expected,"shared explicit negative clock/enable lost its active edge");
        }
        auto invalid=source;
        invalid["modules"]["top"]["cells"]["duplicate_driver"]={{"type","$_NOT_"},{"connections",{
            {"A",json::array({3})},{"Y",json::array({7})}}}};
        bool rejected{};
        try { phy_engine::netlist::netlist nl{}; import_yosys_netlist(nl,invalid.dump(),"top"); }
        catch(std::runtime_error const& error) { rejected=std::string(error.what()).find("multiple cell drivers")!=std::string::npos; }
        require(rejected,"explicit gate preseed bypassed multiple-driver rejection");
        source["modules"]["top"]["cells"]["discarded_inverse"]={{"type","$_NOT_"},{"connections",{
            {"A",json::array({2})},{"Y",json::array({"1"})}}}};
        circuit unused{}; unused.load(source,{{"clk",true},{"en",true}});
        require(unused.imported.models==7,"constant output must retain its own gate and constant driver");
        unused.set("d",true); unused.set("en",false); unused.c.digital_clk();
        unused.set("clk",false); unused.c.digital_clk();
        require(unused.read("q"),"constant-output preseed replaced the real negative clock");
    }
}

void gates_aliases_constants()
{
    auto source = json::parse(R"({"modules":{"top":{"ports":{
      "a":{"direction":"input","bits":[2]},"b":{"direction":"input","bits":[3]},"s":{"direction":"input","bits":[4]},
      "andnot":{"direction":"output","bits":[5]},"ornot":{"direction":"output","bits":[6]},"mux":{"direction":"output","bits":[7]},
      "copy":{"direction":"output","bits":[2]},"zero":{"direction":"output","bits":["0"]},"one":{"direction":"output","bits":["1"]},
      "unknown":{"direction":"output","bits":["x"]},"highz":{"direction":"output","bits":["z"]}},
      "cells":{"g1":{"type":"$_ANDNOT_","connections":{"A":[2],"B":[3],"Y":[5]}},
      "g2":{"type":"$_ORNOT_","connections":{"A":[2],"B":[3],"Y":[6]}},
      "g3":{"type":"$_MUX_","connections":{"A":[2],"B":[3],"S":[4],"Y":[7]}}}}}})");
    circuit test{};
    test.load(source);
    require(test.imported.models == 9, "ANDNOT/ORNOT must use one gate, MUX three, constants four");
    require(test.nodes.at("copy") == test.nodes.at("a"), "net-ID alias was lost");
    require(test.nodes.at("unknown")->node_information.dn.state == logic::indeterminate_state &&
            test.nodes.at("highz")->node_information.dn.state == logic::high_impedence_state, "X/Z constants changed");
    for(unsigned sample{}; sample < 8; ++sample)
    {
        bool const a = (sample & 1u) != 0, b = (sample & 2u) != 0, s = (sample & 4u) != 0;
        test.set("a", a); test.set("b", b); test.set("s", s);
        test.c.digital_clk();
        require(test.read("andnot") == (a && !b) && test.read("ornot") == (a || !b) && test.read("mux") == (s ? b : a), "compact gate truth mismatch");
    }
    auto ascending = json::parse(R"({"modules":{"top":{"ports":{"bus":{"direction":"input","offset":4,"upto":1,"bits":[2,3]}},"cells":{}}}})");
    phy_engine::netlist::netlist nl{};
    auto ports = import_yosys_netlist(nl, ascending.dump(), "top").ports;
    require(ports[0].name == "bus[5]" && ports[1].name == "bus[4]", "ascending range order changed");
}
void trimmed_adders_and_scope_metadata()
{
    for(unsigned outputs{}; outputs<3; ++outputs)
    {
        auto source=json::parse(R"({"modules":{"top":{"ports":{"a":{"direction":"input","bits":[2]},"b":{"direction":"input","bits":[3]}},
          "cells":{"ha":{"type":"PE_HALF_ADDER","connections":{"A":[2],"B":[3]}}}}}})");
        auto& module=source["modules"]["top"];
        if(outputs!=1) { module["ports"]["sum"]={{"direction","output"},{"bits",json::array({4})}}; module["cells"]["ha"]["connections"]["Y"]=json::array({4}); }
        if(outputs!=0) { module["ports"]["carry"]={{"direction","output"},{"bits",json::array({5})}}; module["cells"]["ha"]["connections"]["CO"]=json::array({5}); }
        circuit test{}; test.load(source); require(test.imported.models==1,"half adder did not map to one physical element");
        for(unsigned row{}; row<4; ++row)
        {
            bool const a=row&1u,b=row&2u; test.set("a",a); test.set("b",b); test.c.digital_clk();
            if(outputs!=1) { require(test.read("sum")== (a!=b),"half adder sum-only/both mismatch"); }
            if(outputs!=0) { require(test.read("carry")== (a&&b),"half adder carry-only/both mismatch"); }
        }
    }
    for(bool carry: {false, true})
    {
        auto source = json::parse(R"({"modules":{"top":{"ports":{
          "a":{"direction":"input","bits":[2]},"b":{"direction":"input","bits":[3]},
          "c":{"direction":"input","bits":[4]},"y":{"direction":"output","bits":[5]}},
          "cells":{"core":{"type":"$scopeinfo","parameters":{"TYPE":"child","MODULE":"child"},"connections":{}},
          "fa":{"type":"PE_FULL_ADDER","connections":{"A":[2],"B":[3],"CI":[4]}}}}}})");
        source["modules"]["top"]["cells"]["fa"]["connections"][carry ? "CO" : "Y"] = json::array({5});
        circuit test{};
        test.load(source);
        require(test.imported.cells == 1 && test.imported.models == 1, "scope metadata or trimmed adder changed area");
        for(unsigned sample{}; sample < 8; ++sample)
        {
            unsigned const a = sample & 1u, b = (sample >> 1u) & 1u, c = (sample >> 2u) & 1u;
            test.set("a", a); test.set("b", b); test.set("c", c);
            test.c.digital_clk();
            require(test.read("y") == (carry ? a+b+c >= 2u : ((a+b+c)&1u) != 0u), "trimmed full-adder output mismatch");
        }
    }
    auto source = ff_fixture("$_DFF_PP0_");
    circuit asynchronous{};
    asynchronous.load(source);
    require(asynchronous.imported.warnings.empty(), "lossless asynchronous reset must not warn strict exporter");
    asynchronous.set("d", true);
    asynchronous.c.digital_clk();
    asynchronous.set("clk", true);
    asynchronous.c.digital_clk();
    require(asynchronous.read("q"), "PP0 active clock edge did not store one");
    asynchronous.set("rst", true);
    asynchronous.c.digital_clk();
    require(!asynchronous.read("q"), "PP0 off-edge asynchronous reset did not clear Q");
    asynchronous.set("rst", false);
    asynchronous.c.digital_clk();
    require(!asynchronous.read("q"), "PP0 reset release restored pre-reset Q without a clock edge");
    asynchronous.set("clk", false);
    asynchronous.c.digital_clk();
    require(!asynchronous.read("q"), "PP0 falling edge changed reset-held Q");
    asynchronous.set("clk", true);
    asynchronous.c.digital_clk();
    require(asynchronous.read("q"), "PP0 next active edge did not store fresh data");
    source = ff_fixture("$_DFF_P_");
    source["modules"]["top"]["netnames"]["q"]["attributes"]["init"] = "1";
    circuit initialized{};
    initialized.load(source);
    require(initialized.imported.warnings.size() == 1 && initialized.imported.warnings[0].find("initial Q=1") != std::string::npos,
            "unrepresentable flip-flop initialization must warn strict exporter");
}
} // namespace

int main()
{
    try
    {
        gates_aliases_constants();
        trimmed_adders_and_scope_metadata();
        old_state_swap();
        synchronous_reset_four_state_equivalence();
        synchronous_reset_shared_banks();
        exact_explicit_gate_reuse();
        enabled_flip_flops();
        std::cout << "Yosys JSON import and enabled-FF truth regression passed\n";
        return 0;
    }
    catch(std::exception const& error)
    {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
