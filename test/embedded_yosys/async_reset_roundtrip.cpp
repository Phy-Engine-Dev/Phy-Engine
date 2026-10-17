#include "mapped_cpu_circuit.h"
#include "saved_circuit_io.h"
#include "../../src/embedded_yosys.h"

#include <array>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>

int main(int argc, char** argv)
{
    try
    {
        if(argc < 4 || argc > 7)
        { throw std::runtime_error("usage: async_reset_roundtrip SOURCE.v ORACLE.txt EXPORTED.sav [LEVEL] [TOP] [JSON-DUMP]"); }
        auto const level = static_cast<std::uint8_t>(argc > 4 ? std::stoul(argv[4]) : 4);
        std::ifstream oracle(argv[2]);
        if(!oracle) { throw std::runtime_error("cannot open independent RTL oracle"); }
        std::string metadata_line;
        std::getline(oracle, metadata_line);
        auto const metadata = nlohmann::json::parse(metadata_line);
        std::string const top = argc > 5 ? argv[5] : metadata.at("top").get<std::string>();
        auto const initial = metadata.at("initial_inputs").get<std::unordered_map<std::string, std::uint64_t>>();
        auto synthesized = synthesize_with_embedded_yosys(argv[1], top, level);
        if(argc > 6)
        {
            std::ofstream dump(argv[6]);
            if(!dump) { throw std::runtime_error("cannot open JSON evidence file"); }
            dump << synthesized.netlist_json;
        }
        mapped_cpu_circuit mapped(synthesized.netlist_json, top, initial);
        saved_circuit_io saved(argv[3], initial);
        auto const input_names = metadata.at("inputs").get<std::vector<std::string>>();
        unsigned phase, samples{}, defined_bits{};
        std::string packed;
        while(oracle >> phase)
        {
            if(phase != samples) { throw std::runtime_error("RTL oracle phase ordering changed"); }
            nlohmann::json controls = nlohmann::json::object();
            for(auto const& name : input_names)
            {
                std::uint64_t value;
                if(!(oracle >> value)) { throw std::runtime_error("truncated oracle inputs"); }
                mapped.set(name, value);saved.set(name, value);controls[name]=value;
            }
            if(!(oracle >> packed)) { throw std::runtime_error("truncated oracle outputs"); }
            mapped.settle(); saved.settle();
            std::size_t position{};
            for(auto const& output : metadata.at("outputs"))
            {
                auto const name = output.at(0).get<std::string>();
                auto const width = output.at(1).get<unsigned>();
                if(width > 64 || position+width > packed.size()) { throw std::runtime_error("oracle output width mismatch"); }
                std::uint64_t value{}, mask{};
                for(unsigned bit{}; bit < width; ++bit)
                {
                    auto const digit = packed[position+bit];
                    if(digit != '0' && digit != '1')
                    {
                        if(digit != 'x' && digit != 'z') { throw std::runtime_error("invalid RTL oracle bit"); }
                        continue; // Only source-undefined startup bits are unconstrained.
                    }
                    mask |= std::uint64_t{1} << (width-1-bit);
                    value |= std::uint64_t{digit == '1'} << (width-1-bit);
                    ++defined_bits;
                }
                position += width;
                auto const full_mask = width == 64 ? ~std::uint64_t{} : (std::uint64_t{1} << width)-1;
                if(metadata.contains("defined_after_phase") && samples >= metadata.at("defined_after_phase").get<unsigned>() && mask != full_mask)
                { throw std::runtime_error("RTL oracle became undefined after its initialized phase: " + name); }
                if(!mask) { continue; }
                auto const direct = mapped.read_masked(name, mask), physical = saved.read_masked(name, mask);
                if(direct != value || physical != value)
                {
                    throw std::runtime_error("RTL phase " + std::to_string(phase) + ", inputs=" + controls.dump() +
                        ": " + name + " expected=" + std::to_string(value) + ", mask=" + std::to_string(mask) +
                        ", source-JSON=" + std::to_string(direct) + ", loaded-SAV=" + std::to_string(physical));
                }
            }
            if(position != packed.size()) { throw std::runtime_error("extra RTL oracle output bits"); }
            ++samples;
        }
        if(!oracle.eof() || samples < 40 || !defined_bits) { throw std::runtime_error("independent RTL oracle is incomplete"); }
        if(!mapped.imported.warnings.empty())
        { throw std::runtime_error("lossless async reset emitted warning: " + mapped.imported.warnings.front()); }
        std::cout << "Lossless async reset source/JSON/SAV PASS: " << top << ", " << samples
                  << " phases, " << defined_bits << " source-defined bit checks\n";
        return 0;
    }
    catch(std::exception const& error) { std::cerr << error.what() << '\n'; return 1; }
}
