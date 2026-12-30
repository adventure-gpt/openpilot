# How to plan a hardware project

The way [CAMERAS.md](CAMERAS.md) was made, so that the next one (LiDAR, the radar gateway, another car, another hobby) can be done the same way. Copy the list,
answer each point in the project's own page, and keep the order: each step can end the project or change it cheaply, before money is spent.

1. **Say what it must do, in numbers.** Not "blind spot cameras" but "see the whole next lane from the front seats to 8 m behind the bumper". Write down what he
   asked for in his words, and which parts of it are open.
2. **Measure what is there.** Look at the device itself, not only its data sheet: ports, drivers in the kernel, free disk, power, temperature. Read-only. For the
   cameras this decided the architecture in one command: no USB camera driver, Ethernet driver present, disk 88% full.
3. **Score the alternatives with one ruler.** Write a small program that measures every arrangement the same way, his own among them. Then attack it:
   - does the "nothing added" case give a believable number? (Here it gave 0% at first: the program had put the 3X inside the roof.)
   - does the winner still win with random weights, with one part broken, with everything mounted 5 degrees off?
   - search all combinations, so that the best one isn't just the best one somebody thought of.
4. **Buy the hard part finished.** Find who sells the difficult piece working, and check the pair, not the parts: the maker's own compatibility table, the
   driver, the input voltage, the connector. Design a board only for what nobody sells.
5. **Decide what happens when it fails.** Cable cut, box dead, lens dirty, wrong time. The car must then behave exactly as without the project.
6. **Parts list as a table** (`parts.csv`): step, part number, seller, number, low, expected and high price, and whether the price is *listed*, *quoted*, *calculated*
   or an *estimate*, with the address it came from. Totals are computed and tested, never typed.
7. **Real quotes** from the makers' calculators, with the date and every option. Say what couldn't be quoted and why.
8. **Steps that each prove one thing**, cheapest doubt first. Every step has a price, a pass mark in numbers, and a reason to stop.
9. **Say what is known and how**: measured, from the maker, from a shop page, calculated, assumed. List what only the real thing can answer.
10. **Nothing bought, nothing on the car, until he says so.**

## Page template

```text
# <Project>
Status, date, what has been bought or changed (nothing).
## The answer            what to build, what it gives, what it costs, the first step and its price
## What it must do       numbers
## What is there         measured facts, with the command
## Arrangements          the table of the scoring program, and why the winner wins
## How it works          picture, data, power, time, what it may and may not do, failure behavior
## Parts and cost        from parts.csv, low, expected, high
## Steps                 price, pass mark, when to stop
## Risks                 worst first
## Not known yet
## Sources
```

## Mistakes this method caught

| Mistake | Caught by |
|---|---|
| Cameras inside the car's body in the model, so they saw nothing | Looking at the "nothing added" case; now a test |
| A camera and a computer from the same maker that don't work together | Reading the compatibility table on the camera's page |
| A computer that needs 19 V in a 12 V car | Reading the data sheet, not the shop page |
| A computer without a video encoder | Checking the smaller model of the same family |
