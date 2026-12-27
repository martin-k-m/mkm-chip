.PHONY: test demo clean

# -f stops at the first failure, which is the one to fix first.
test:
	python3 -m unittest -f test_memsel.py

demo:
	@python3 memsel.py --depth 1000 --width 40 --ports 1rw --max-ns 0.75 --out build
	@echo && echo "Verilog in memsel/build:" && ls build

clean:
	rm -rf build
