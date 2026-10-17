#pragma once

#include <phy_engine/netlist/netlist.h>

#include <array>
#include <string_view>
#include <unordered_map>
#include <unordered_set>
#include <vector>

namespace phy_engine::phy_lab_wrapper::pe_to_pl::detail
{
// PhysicsLab D and JK cells already expose ~Q at physical pin 1. Keep the
// source PE graph intact and replace only an explicitly driven NOT(Q) during
// export. Unknown models, analog nodes, multiple drivers and control cones
// are conservative barriers.
inline auto complementary_ff_inverters(::phy_engine::netlist::netlist const& nl)
{
    using model = ::phy_engine::model::model_base;
    using node = ::phy_engine::model::node_t;
    struct pins
    {
        ::phy_engine::model::pin_view view{};
        std::array<std::size_t,8> outputs{};
        std::size_t count{};
        bool combinational{}, known{}, ff{};
    };
    std::unordered_map<model const*,pins> models;
    std::unordered_map<node const*,std::vector<model const*>> drivers;
    std::unordered_set<node const*> barriers;
    std::vector<node const*> control;
    for(auto const& block: nl.models)
    {
        for(auto const* m=block.begin; m!=block.curr; ++m)
        {
            if(m->type!=::phy_engine::model::model_type::normal || !m->ptr) { continue; }
            auto const raw=m->ptr->get_model_name();
            std::string_view name{reinterpret_cast<char const*>(raw.data()),raw.size()};
            pins p{}; p.view=m->ptr->generate_pin_view();
            auto output=[&](std::size_t index) { p.outputs[p.count++]=index; p.known=true; };
            auto clock=[&](std::size_t index) { if(index<p.view.size && p.view.pins[index].nodes) { control.push_back(p.view.pins[index].nodes); } };
            if(name=="INPUT") { output(0); }
            else if(name=="EIGHT_BIT_INPUT") { for(std::size_t i{}; i<8; ++i) { output(i); } }
            else if(name=="OUTPUT" || name=="EIGHT_BIT_DISPLAY") { p.known=true; }
            else if(name=="NOT" || name=="YES") { output(1); p.combinational=true; }
            else if(name=="AND" || name=="OR" || name=="NAND" || name=="NOR" || name=="XOR" || name=="XNOR" || name=="IMP" || name=="NIMP")
            { output(2); p.combinational=true; }
            else if(name=="HALF_ADDER" || name=="HALF_SUB") { output(2); output(3); p.combinational=true; }
            else if(name=="FULL_ADDER" || name=="FULL_SUB") { output(3); output(4); p.combinational=true; }
            else if(name=="DFF") { output(2); clock(1); p.ff=true; }
            else if(name=="JKFF") { output(3); clock(2); p.ff=true; }
            else if(name=="DFF_ARSTN") { output(3); clock(1); clock(2); }
            else if(name=="DLATCH") { output(2); clock(1); }
            if(!p.known)
            {
                for(std::size_t i{}; i<p.view.size; ++i)
                { if(auto* n=p.view.pins[i].nodes) { barriers.insert(n); control.push_back(n); } }
            }
            for(std::size_t i{}; i<p.count; ++i)
            {
                if(p.outputs[i]<p.view.size)
                { if(auto* n=p.view.pins[p.outputs[i]].nodes) { drivers[n].push_back(m); } }
            }
            models.emplace(m,p);
        }
    }
    std::unordered_set<node const*> controls;
    for(std::size_t at{}; at<control.size(); ++at)
    {
        auto* n=control[at];
        if(!controls.insert(n).second) { continue; }
        auto found=drivers.find(n);
        if(found==drivers.end()) { continue; }
        for(auto* producer: found->second)
        {
            auto const& p=models.at(producer);
            if(!p.combinational) { continue; }
            for(std::size_t i{}; i<p.view.size; ++i)
            {
                bool is_output{};
                for(std::size_t j{}; j<p.count; ++j) { is_output=is_output || i==p.outputs[j]; }
                if(!is_output && p.view.pins[i].nodes) { control.push_back(p.view.pins[i].nodes); }
            }
        }
    }
    std::unordered_map<model const*,model const*> folded;
    for(auto const& [m,p]: models)
    {
        if(m->ptr->get_model_name()!=u8"NOT" || p.view.size!=2) { continue; }
        auto* input=p.view.pins[0].nodes;
        auto* output=p.view.pins[1].nodes;
        if(!input || !output || input==output || input->num_of_analog_node || output->num_of_analog_node ||
           barriers.contains(input) || barriers.contains(output) || controls.contains(output)) { continue; }
        auto source=drivers.find(input), target=drivers.find(output);
        if(source==drivers.end() || source->second.size()!=1 || target==drivers.end() || target->second.size()!=1 || target->second[0]!=m) { continue; }
        auto* ff=source->second[0];
        if(models.at(ff).ff) { folded.emplace(m,ff); }
    }
    return folded;
}
} // namespace phy_engine::phy_lab_wrapper::pe_to_pl::detail
