#include "physicslab_extract.h"
#include "kernel/yosys.h"
#include "kernel/celltypes.h"
#include "kernel/sigtools.h"

#include <algorithm>
#include <array>
#include <bit>
#include <cstdint>
#include <map>
#include <optional>
#include <set>
#include <string_view>
#include <stdexcept>
#include <utility>
#include <vector>

namespace
{
using namespace Yosys;
using Bit = RTLIL::SigBit;
using Cut = std::vector<Bit>;
using Cell = RTLIL::Cell;
using Module = RTLIL::Module;

struct Gate
{
    Cell* cell{};
    std::vector<Bit> inputs{};
    unsigned cost{1};
};

struct Graph
{
    Module* module;
    SigMap signals;
    std::map<Bit, Gate> gates{};
    std::map<Bit, unsigned> uses{};
    std::set<Bit> protected_bits{}, defined{}, clock_bits{};
    std::map<Bit, std::vector<Bit>> inverses{};

    Graph(Module* mod, CellTypes const& types): module(mod), signals(mod)
    {
        std::map<Bit, unsigned> drivers;
        for(auto* wire: module->wires())
        {
            if(!wire->port_input && !wire->port_output) { continue; }
            for(auto bit: signals(RTLIL::SigSpec(wire)))
            {
                protected_bits.insert(bit);
                if(wire->port_input) { defined.insert(bit); ++drivers[bit]; }
            }
        }
        for(auto* cell: module->cells())
        {
            for(auto const& [port, connection]: cell->connections())
            {
                for(auto bit: signals(connection))
                {
                    if(types.cell_output(cell->type, port)) { ++drivers[bit]; defined.insert(bit); }
                    else { ++uses[bit]; }
                }
            }
        }
        for(auto* cell: module->cells())
        {
            auto gate = decode(cell);
            if(!gate || !cell->hasPort(ID::Y) || cell->getPort(ID::Y).size() != 1) { continue; }
            auto const output = signals(cell->getPort(ID::Y)[0]);
            if(!output.wire || drivers[output] != 1) { continue; }
            gates.emplace(output, std::move(*gate));
            if(cell->type == ID($_NOT_)) { inverses[gates.at(output).inputs[0]].push_back(output); }
        }
        // Preserve clock circuitry structurally, including its full fan-in.
        // Packing data gates never creates or changes a clock gate.
        std::vector<Bit> clocks;
        for(auto* cell: module->cells())
        {
            if(!cell->is_builtin_ff()) { continue; }
            for(auto port: {ID::C, ID::CLK})
            { if(cell->hasPort(port)) { for(auto bit: signals(cell->getPort(port))) { clocks.push_back(bit); } } }
        }
        for(std::size_t i{}; i<clocks.size(); ++i)
        {
            auto const bit=clocks[i];
            if(!clock_bits.insert(bit).second) { continue; }
            protected_bits.insert(bit);
            if(gates.contains(bit)) { for(auto input: gates.at(bit).inputs) { clocks.push_back(input); } }
        }
    }

    std::optional<Gate> decode(Cell* cell)
    {
        unsigned arity{}, cost{1};
        if(cell->type.in(ID($_BUF_), ID($_NOT_))) { arity = 1; }
        else if(cell->type.in(ID($_AND_), ID($_NAND_), ID($_OR_), ID($_NOR_), ID($_XOR_), ID($_XNOR_), ID($_ANDNOT_), ID($_ORNOT_))) { arity = 2; }
        // Compound gates have one mandatory output gate. The importer's
        // generated subgates may be shared, so do not credit their removal.
        else if(cell->type.in(ID($_MUX_), ID($_NMUX_))) { arity = 3; }
        else if(cell->type.in(ID($_AOI3_), ID($_OAI3_))) { arity = 3; }
        else if(cell->type.in(ID($_AOI4_), ID($_OAI4_))) { arity = 4; }
        else { return {}; }
        std::array<RTLIL::IdString, 4> ports{ID::A, ID::B, ID::C, ID::D};
        if(cell->type.in(ID($_MUX_), ID($_NMUX_))) { ports[2] = ID::S; }
        Gate result{cell, {}, cost};
        for(unsigned i{}; i < arity; ++i)
        {
            if(!cell->hasPort(ports[i]) || cell->getPort(ports[i]).size() != 1) { return {}; }
            result.inputs.push_back(signals(cell->getPort(ports[i])[0]));
        }
        return result;
    }
};

struct CutFinder
{
    Graph const& graph;
    std::map<std::pair<Bit,unsigned>, std::vector<Cut>> memo{};
    static constexpr unsigned depth = 6, limit = 64;

    std::vector<Cut> const& cuts(Bit root, unsigned remaining)
    {
        auto const key = std::make_pair(root, remaining);
        if(auto it = memo.find(key); it != memo.end()) { return it->second; }
        std::set<Cut> result;
        if(root.wire) { result.insert(Cut{root}); }
        else if(root.data == RTLIL::State::S0 || root.data == RTLIL::State::S1) { result.insert(Cut{}); }
        if(remaining && graph.gates.contains(root))
        {
            std::set<Cut> combined{Cut{}};
            for(auto input: graph.gates.at(root).inputs)
            {
                std::set<Cut> next;
                for(auto const& left: combined)
                {
                    for(auto const& right: cuts(input, remaining-1))
                    {
                        Cut merged;
                        std::set_union(left.begin(), left.end(), right.begin(), right.end(), std::back_inserter(merged));
                        if(merged.size() <= 3) { next.insert(std::move(merged)); }
                    }
                }
                combined = std::move(next);
                if(combined.size() > limit)
                {
                    // Stable pruning prefers small cuts; runtime and memory are bounded.
                    std::vector<Cut> ordered(combined.begin(), combined.end());
                    std::stable_sort(ordered.begin(), ordered.end(), [](auto const& a, auto const& b) { return a.size() < b.size(); });
                    combined.clear();
                    combined.insert(ordered.begin(), ordered.begin()+limit);
                }
            }
            result.insert(combined.begin(), combined.end());
        }
        std::vector<Cut> ordered(result.begin(), result.end());
        std::stable_sort(ordered.begin(), ordered.end(), [](auto const& a, auto const& b) { return a.size() < b.size(); });
        if(ordered.size() > limit) { ordered.resize(limit); }
        return memo.emplace(key, std::move(ordered)).first->second;
    }

    std::optional<unsigned> truth(Bit root, Cut const& cut)
    {
        unsigned const mask = cut.size() == 2 ? 15u : 255u;
        std::map<Bit,unsigned> values;
        std::set<Bit> active;
        for(unsigned variable{}; variable < cut.size(); ++variable)
        {
            unsigned table{};
            for(unsigned row{}; row < (1u << cut.size()); ++row) { if(row & (1u << variable)) { table |= 1u << row; } }
            values[cut[variable]] = table;
        }
        auto evaluate = [&](auto&& self, Bit bit, unsigned remaining) -> std::optional<unsigned> {
            if(!bit.wire)
            {
                if(bit.data == RTLIL::State::S0) { return 0; }
                if(bit.data == RTLIL::State::S1) { return mask; }
                return {}; // No X/Z don't-care reasoning in this pass.
            }
            if(values.contains(bit)) { return values.at(bit); }
            if(!remaining || !graph.gates.contains(bit) || !active.insert(bit).second) { return {}; }
            auto const& gate = graph.gates.at(bit);
            std::array<unsigned,4> v{};
            for(unsigned i{}; i < gate.inputs.size(); ++i)
            {
                auto value = self(self, gate.inputs[i], remaining-1);
                if(!value) { active.erase(bit); return {}; }
                v[i] = *value;
            }
            auto type = gate.cell->type;
            unsigned y{};
            if(type == ID($_BUF_)) y=v[0];
            else if(type == ID($_NOT_)) y=~v[0];
            else if(type == ID($_AND_)) y=v[0]&v[1];
            else if(type == ID($_NAND_)) y=~(v[0]&v[1]);
            else if(type == ID($_OR_)) y=v[0]|v[1];
            else if(type == ID($_NOR_)) y=~(v[0]|v[1]);
            else if(type == ID($_XOR_)) y=v[0]^v[1];
            else if(type == ID($_XNOR_)) y=~(v[0]^v[1]);
            else if(type == ID($_ANDNOT_)) y=v[0]&~v[1];
            else if(type == ID($_ORNOT_)) y=v[0]|~v[1];
            else if(type == ID($_MUX_)) y=(v[0]&~v[2])|(v[1]&v[2]);
            else if(type == ID($_NMUX_)) y=~((v[0]&~v[2])|(v[1]&v[2]));
            else if(type == ID($_AOI3_)) y=~((v[0]&v[1])|v[2]);
            else if(type == ID($_OAI3_)) y=~((v[0]|v[1])&v[2]);
            else if(type == ID($_AOI4_)) y=~((v[0]&v[1])|(v[2]&v[3]));
            else if(type == ID($_OAI4_)) y=~((v[0]|v[1])&(v[2]|v[3]));
            else { active.erase(bit); return {}; }
            active.erase(bit);
            values[bit] = y&mask;
            return y&mask;
        };
        return evaluate(evaluate, root, depth+2);
    }
};

using Functions = std::map<unsigned,std::vector<Bit>>;
struct Plan
{
    Cut leaves;
    unsigned phase{}, gain{}, sum{}, carry{};
    int subtract_pivot{-1};
    std::array<std::vector<Bit>,4> outputs; // Sum, inverted sum, carry, inverted carry.
    std::vector<Bit> inputs;
    std::set<Bit> missing_inverses{}, removed{};
    unsigned removed_cost{}, inserted_cost{};
};

unsigned carry_truth(unsigned count, unsigned phase)
{
    unsigned table{};
    for(unsigned row{}; row < (1u<<count); ++row)
    {
        unsigned const ones = std::popcount(row^phase);
        if(ones >= 2) { table |= 1u<<row; }
    }
    return table;
}

std::optional<Plan> plan(Graph const& graph, Cut const& leaves, Functions const& functions, unsigned phase, int subtract_pivot=-1)
{
    Plan p{}; p.leaves=leaves; p.phase=phase; p.subtract_pivot=subtract_pivot;
    unsigned const mask = leaves.size()==2 ? 15u : 255u;
    p.sum = (leaves.size()==2 ? 6u : 150u) ^ ((std::popcount(phase)&1u) ? mask : 0u);
    p.carry = carry_truth(leaves.size(),phase ^ (subtract_pivot<0 ? 0u : 1u<<subtract_pivot));
    std::array<unsigned,4> truths{p.sum,p.sum^mask,p.carry,p.carry^mask};
    for(unsigned port{}; port < 4; ++port)
    {
        if(!functions.contains(truths[port])) { continue; }
        for(auto root: functions.at(truths[port])) { if(graph.gates.contains(root)) { p.outputs[port].push_back(root); p.removed.insert(root); } }
    }
    if(p.removed.empty()) { return {}; }
    // A half-adder replaces two independently live output functions, not a
    // single XOR/AND which already costs one physical element.
    if(leaves.size()==2 && ((p.outputs[0].empty() && p.outputs[1].empty()) || (p.outputs[2].empty() && p.outputs[3].empty()))) { return {}; }
    auto protected_bits = graph.protected_bits;
    for(unsigned input{}; input < leaves.size(); ++input)
    {
        auto bit = leaves[input];
        if(!graph.defined.contains(bit)) { return {}; } // An earlier rewrite may have pruned this initial cut boundary.
        if(phase & (1u<<input))
        {
            bool found{};
            if(auto it = graph.inverses.find(bit); it != graph.inverses.end())
            {
                for(auto inverse: it->second)
                {
                    if(graph.defined.contains(inverse) && !p.removed.contains(inverse)) { bit=inverse; found=true; break; }
                }
            }
            if(!found) { p.missing_inverses.insert(bit); }
        }
        p.inputs.push_back(bit); protected_bits.insert(bit);
    }
    for(auto root: p.removed) { if(protected_bits.contains(root) && std::find(p.inputs.begin(),p.inputs.end(),root)!=p.inputs.end()) { return {}; } }
    std::map<Bit,unsigned> decremented;
    std::vector<Bit> queue(p.removed.begin(),p.removed.end());
    for(std::size_t at{}; at < queue.size(); ++at)
    {
        auto const& gate = graph.gates.at(queue[at]);
        p.removed_cost += gate.cost;
        for(auto input: gate.inputs)
        {
            auto const count = ++decremented[input];
            auto it = graph.uses.find(input);
            if(it!=graph.uses.end() && count==it->second && !protected_bits.contains(input) && graph.gates.contains(input) && p.removed.insert(input).second)
            { queue.push_back(input); }
        }
    }
    p.inserted_cost=1u+static_cast<unsigned>(p.missing_inverses.size())+!p.outputs[1].empty()+!p.outputs[3].empty();
    if(p.removed_cost<=p.inserted_cost) { return {}; }
    p.gain=p.removed_cost-p.inserted_cost;
    return p;
}

void primitive(RTLIL::Design& design, bool full, bool subtract=false)
{
    auto const name=RTLIL::escape_id(subtract ? (full ? "PE_FULL_SUBTRACTOR" : "PE_HALF_SUBTRACTOR") : (full ? "PE_FULL_ADDER" : "PE_HALF_ADDER"));
    std::array<char const*,5> ports{"A","B",subtract ? "BI" : "CI","Y",subtract ? "BO" : "CO"};
    if(auto* existing=design.module(name))
    {
        if(!existing->get_bool_attribute(ID::blackbox)) { throw std::runtime_error("PhysicsLab primitive name is reserved: "+name); }
        for(auto port: ports)
        {
            if(!full && (std::string_view(port)=="CI" || std::string_view(port)=="BI")) { continue; }
            auto* wire=existing->wire(RTLIL::escape_id(port));
            bool const input=std::string_view(port)!="Y" && std::string_view(port)!="CO" && std::string_view(port)!="BO";
            if(!wire || wire->width!=1 || wire->port_input!=input || wire->port_output==input)
            { throw std::runtime_error("PhysicsLab primitive port mismatch: "+name); }
        }
        return;
    }
    auto* module=design.addModule(name);
    module->set_bool_attribute(ID::blackbox);
    unsigned index{};
    for(auto port: ports)
    {
        if(!full && (std::string_view(port)=="CI" || std::string_view(port)=="BI")) { continue; }
        auto* wire=module->addWire(RTLIL::escape_id(port)); wire->port_id=++index;
        wire->port_input=index<=(full ? 3u : 2u); wire->port_output=!wire->port_input;
    }
    module->fixup_ports();
}

void apply(Graph& graph, Plan const& p)
{
    auto* module=graph.module;
    auto invert=[&](Bit input, Bit output) {
        auto* cell=module->addCell(NEW_ID,ID($_NOT_)); cell->setPort(ID::A,input); cell->setPort(ID::Y,output);
        graph.gates[output]=Gate{cell,{input},1}; graph.defined.insert(output); ++graph.uses[input]; graph.inverses[input].push_back(output);
    };
    auto inputs=p.inputs;
    for(unsigned i{}; i<inputs.size(); ++i)
    {
        if((p.phase&(1u<<i)) && p.missing_inverses.contains(p.leaves[i]))
        { inputs[i]=module->addWire(NEW_ID); invert(p.leaves[i],inputs[i]); }
    }
    bool const full=inputs.size()==3;
    bool const subtract=p.subtract_pivot>=0;
    if(subtract) { std::swap(inputs[0],inputs[p.subtract_pivot]); }
    auto* macro=module->addCell(NEW_ID,RTLIL::escape_id(subtract ? (full ? "PE_FULL_SUBTRACTOR" : "PE_HALF_SUBTRACTOR") : (full ? "PE_FULL_ADDER" : "PE_HALF_ADDER")));
    for(unsigned i{}; i<inputs.size(); ++i) { macro->setPort(i==0 ? ID::A : i==1 ? ID::B : subtract ? RTLIL::escape_id("BI") : ID::CI,inputs[i]); ++graph.uses[inputs[i]]; }
    for(unsigned output{}; output<2; ++output)
    {
        auto const& direct=p.outputs[2u*output]; auto const& inverse=p.outputs[2u*output+1u];
        Bit value=direct.empty() ? Bit(module->addWire(NEW_ID)) : direct.front();
        macro->setPort(output==0 ? ID::Y : subtract ? RTLIL::escape_id("BO") : ID::CO,value); graph.defined.insert(value);
        for(auto root: direct) { if(root!=value) { module->connect(root,value); } }
        // The initial use graph does not include newly connected aliases.
        // Keep their representative alive during later ancestor pruning;
        // replacing that root directly is safe because its wire is re-driven.
        if(direct.size()>1) { graph.protected_bits.insert(value); }
        if(!inverse.empty())
        {
            auto const complemented=inverse.front(); invert(value,complemented);
            for(auto root: inverse) { if(root!=complemented) { module->connect(root,complemented); } }
            if(inverse.size()>1) { graph.protected_bits.insert(complemented); }
        }
    }
}
}

physicslab_extract_stats extract_physicslab_cells(Yosys::RTLIL::Design& design)
{
    using namespace Yosys;
    physicslab_extract_stats stats{};
    primitive(design,true); primitive(design,false); primitive(design,true,true); primitive(design,false,true);
    CellTypes types; types.setup(&design);
    for(auto* module: design.selected_modules())
    {
        if(module->get_bool_attribute(ID::blackbox)) { continue; }
        Graph graph(module,types);
        CutFinder finder{graph,{}};
        std::map<Cut,Functions> groups;
        for(auto const& [root,gate]: graph.gates)
        {
            (void)gate;
            if(graph.clock_bits.contains(root)) { continue; }
            for(auto const& cut: finder.cuts(root,CutFinder::depth))
            {
                if(cut.size()<2 || std::find(cut.begin(),cut.end(),root)!=cut.end()) { continue; }
                auto truth=finder.truth(root,cut);
                if(!truth) { continue; }
                bool useful=cut.size()==3 ? (*truth==150u || *truth==105u)
                                          : (*truth==6u || *truth==9u || std::popcount(*truth)==1 || std::popcount(*truth)==3);
                if(cut.size()==3)
                { for(unsigned phase{}; phase<8; ++phase) { useful=useful || *truth==carry_truth(3,phase); } }
                if(useful) { groups[cut][*truth].push_back(root); }
            }
        }
        std::size_t replacements{};
        for(auto const& [leaves,functions]: groups)
        {
            for(unsigned round{}; round<(1u<<leaves.size()) && replacements<1024; ++round)
            {
                std::optional<Plan> best;
                for(unsigned phase{}; phase<(1u<<leaves.size()); ++phase)
                {
                    for(int pivot=-1;pivot<static_cast<int>(leaves.size());++pivot)
                    {
                        auto candidate=plan(graph,leaves,functions,phase,pivot);
                        if(candidate && (!best || candidate->gain>best->gain)) { best=std::move(candidate); }
                    }
                }
                if(!best) { break; }
                // Preserve shared fanout: only roots and now-unused ancestors
                // above the new macro inputs are removed. Port wires stay intact.
                std::vector<std::pair<Bit,Gate>> old;
                for(auto bit: best->removed) { old.emplace_back(bit,graph.gates.at(bit)); }
                for(auto const& [bit,gate]: old)
                {
                    graph.gates.erase(bit); graph.defined.erase(bit);
                    for(auto input: gate.inputs) { --graph.uses[input]; }
                }
                apply(graph,*best);
                for(auto const& [bit,gate]: old)
                {
                    module->remove(gate.cell);
                    for(auto const& outputs: best->outputs)
                    { if(std::find(outputs.begin(),outputs.end(),bit)!=outputs.end()) { graph.defined.insert(bit); } }
                }
                if(best->subtract_pivot>=0) { if(leaves.size()==3) { ++stats.full_subtractors; } else { ++stats.half_subtractors; } }
                else if(leaves.size()==3) { ++stats.full_adders; } else { ++stats.half_adders; }
                stats.removed_models+=best->removed_cost; stats.inserted_models+=best->inserted_cost; ++replacements;
            }
        }
    }
    return stats;
}
