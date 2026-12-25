# Image credits

The food photos in `web/images/` come from Wikimedia Commons and are used as
**representative images** for dishes and restaurant cuisines, not as photos of the actual
dishes sold by any restaurant in this demo. Each card labels them “Representative image”.
Images were scaled down by Wikimedia Commons' thumbnail service to 960 px wide; the UI crops
them to fit cards with CSS `object-fit: cover`. No other edits were made.

`data/dishes.json` assigns a local representative photo to every dish record, and
`data/restaurants.json` assigns a local cuisine cover photo to every restaurant record. Every
base dish maps to a distinct credited photo, so two different dishes never share the same
picture. Dishes with several credited photos (Vada Pav and the burger options) rotate those
photos across restaurants so the same dish does not show an identical picture at every
restaurant. The top-level files (`dosa.jpg`, `biryani_veg.jpg`, etc.) are the original
category photos; `dish_*` files are per-dish photos and `restaurant_*` files are per-cuisine
covers (some covers reuse the same credited source photo as a matching dish).

| Local file | Wikimedia Commons source | Author | License |
|---|---|---|---|
| `dosa.jpg` | [Masala Dosa 2023.jpg](https://commons.wikimedia.org/wiki/File:Masala_Dosa_2023.jpg) | Yakshitha | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `idli.jpg` | [Idli sambar.JPG](https://commons.wikimedia.org/wiki/File:Idli_sambar.JPG) | Shobha Elizabeth John | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `samosa.jpg` | [Samosa.jpg](https://commons.wikimedia.org/wiki/File:Samosa.jpg) | Aotearoa | [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/) |
| `biryani_veg.jpg` | [Veg Biryani.jpg](https://commons.wikimedia.org/wiki/File:Veg_Biryani.jpg) | R103090 | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `biryani_chicken.jpg` | [Chicken Hyderabadi Biryani.JPG](https://commons.wikimedia.org/wiki/File:Chicken_Hyderabadi_Biryani.JPG) | Dheerajk88 | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `paneer.jpg` | [Matar-Paneer.JPG](https://commons.wikimedia.org/wiki/File:Matar-Paneer.JPG) | Mdsmds0 | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `chaat.jpg` | [Basket Chat.jpg](https://commons.wikimedia.org/wiki/File:Basket_Chat.jpg) | Nizil Shah | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dessert.jpg` | [Gulab Jamun Delhi.JPG](https://commons.wikimedia.org/wiki/File:Gulab_Jamun_Delhi.JPG) | Irfan ali k c | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `thali.jpg` | [Indian Thali.jpg](https://commons.wikimedia.org/wiki/File:Indian_Thali.jpg) | Paridh | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `chole_bhature.jpg` | [Chole Bhature from Nagpur.JPG](https://commons.wikimedia.org/wiki/File:Chole_Bhature_from_Nagpur.JPG) | Dheerajk88 | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `pav_bhaji.jpg` | [Pav bhaji SWW.jpg](https://commons.wikimedia.org/wiki/File:Pav_bhaji_SWW.jpg) | Solowomanwalks | [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/) |
| `dish_aloo_paratha.jpg` | [Triangle_paratha_(cropped).JPG](https://commons.wikimedia.org/wiki/File:Triangle_paratha_(cropped).JPG) | Nithyasrm | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_bhel_puri.jpg` | [Bhelpuri,_street_food_of_India.jpg](https://commons.wikimedia.org/wiki/File:Bhelpuri,_street_food_of_India.jpg) | Mahimaagarwal557 | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_butter_chicken.jpg` | [Butter_Chicken_&_Butter_Naan_-_Home_-_Chandigarh_-_India_-_0006.jpg](https://commons.wikimedia.org/wiki/File:Butter_Chicken_%26_Butter_Naan_-_Home_-_Chandigarh_-_India_-_0006.jpg) | Yuvraj Singh 97 | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_chettinad_chicken.jpg` | [Chettinad_Chicken_Fry-Home-AndhraPradesh-005.jpg](https://commons.wikimedia.org/wiki/File:Chettinad_Chicken_Fry-Home-AndhraPradesh-005.jpg) | M N Swarna | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_chicken_burger.jpg` | [Chicken-burger-combo (1).jpg](https://commons.wikimedia.org/wiki/File:Chicken-burger-combo_(1).jpg) | Chikex | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_chicken_burger_2.jpg` | [Hog's Chicken Burger, Hog's Breath Cafe Kelmscott, 2026 (01).jpg](https://commons.wikimedia.org/wiki/File:Hog%27s_Chicken_Burger,_Hog%27s_Breath_Cafe_Kelmscott,_2026_(01).jpg) | Bahnfrend | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_chicken_kathi_roll.jpg` | [Kolkata_Rolls.jpg](https://commons.wikimedia.org/wiki/File:Kolkata_Rolls.jpg) | Satyajit Dhawale (Satyajit888) | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_chilli_paneer.jpg` | [ChilliPaneer HomeMade Mumbai.jpg](https://commons.wikimedia.org/wiki/File:ChilliPaneer_HomeMade_Mumbai.jpg) | Shah Naisargi | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_chocolate_brownie.jpg` | [Chocolatebrownie.JPG](https://commons.wikimedia.org/wiki/File:Chocolatebrownie.JPG) | Ɱ | [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/) |
| `dish_crab_masala.jpg` | [Caril_de_caranguejo.jpg](https://commons.wikimedia.org/wiki/File:Caril_de_caranguejo.jpg) | Adriao | [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/) |
| `dish_dabeli.jpg` | [Daabeli.JPG](https://commons.wikimedia.org/wiki/File:Daabeli.JPG) | Kanikatwl | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_dal_makhani.jpg` | [Punjabi_style_Dal_Makhani.jpg](https://commons.wikimedia.org/wiki/File:Punjabi_style_Dal_Makhani.jpg) | Radhikamprabhu82 | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_egg_biryani.jpg` | [Hyderabadi egg biryani.jpg](https://commons.wikimedia.org/wiki/File:Hyderabadi_egg_biryani.jpg) | Ravi Dwivedi | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_egg_fried_rice.jpg` | [Chinese_fried_rice_by_stu_spivack_in_Cleveland,_OH.jpg](https://commons.wikimedia.org/wiki/File:Chinese_fried_rice_by_stu_spivack_in_Cleveland,_OH.jpg) | stu_spivack from C & Y Chinese Restaurant in Cleveland's Chinatown, Ohio | [CC BY-SA 2.0](https://creativecommons.org/licenses/by-sa/2.0/) |
| `dish_fish_fry.jpg` | [Fish_fry_(16305359697).jpg](https://commons.wikimedia.org/wiki/File:Fish_fry_(16305359697).jpg) | goanfishcurryrice3 | [CC BY-SA 2.0](https://creativecommons.org/licenses/by-sa/2.0/) |
| `dish_fruit_custard.jpg` | [Custard.jpg](https://commons.wikimedia.org/wiki/File:Custard.jpg) | Interiot (Wikimedia Commons) | [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/) |
| `dish_grilled_chicken_bowl.jpg` | [Grilled_chicken,_fries_and_salad.jpg](https://commons.wikimedia.org/wiki/File:Grilled_chicken,_fries_and_salad.jpg) | E4024 | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_jeera_rice.jpg` | [Jeera-rice.JPG](https://commons.wikimedia.org/wiki/File:Jeera-rice.JPG) | Sonia Goyal | [CC BY-SA 2.0](https://creativecommons.org/licenses/by-sa/2.0/) |
| `dish_kadai_paneer.jpg` | [Kadai_Paneer-Delhi-12.jpg](https://commons.wikimedia.org/wiki/File:Kadai_Paneer-Delhi-12.jpg) | Koynadalmia | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_kung_pao_chicken.jpg` | [Kung-pao-shanghai.jpg](https://commons.wikimedia.org/wiki/File:Kung-pao-shanghai.jpg) | Steven G. Johnson | [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/) |
| `dish_lemon_rice.jpg` | [Chitranna_and_Payasa.jpg](https://commons.wikimedia.org/wiki/File:Chitranna_and_Payasa.jpg) | Radhikapavan | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_medu_vada.jpg` | [Medu_Vada.JPG](https://commons.wikimedia.org/wiki/File:Medu_Vada.JPG) | Lubnakarim06 | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_millet_khichdi.jpg` | [Dall_Khichdi.jpg](https://commons.wikimedia.org/wiki/File:Dall_Khichdi.jpg) | Rpande | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_mutton_biryani.jpg` | ["Hyderabadi_Dum_Biryani".jpg](https://commons.wikimedia.org/wiki/File:%22Hyderabadi_Dum_Biryani%22.jpg) | Mahi Tatavarty | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_mysore_masala_dosa.jpg` | [Mysore Masala Dosa 2026 01.jpg](https://commons.wikimedia.org/wiki/File:Mysore_Masala_Dosa_2026_01.jpg) | Shruti.shah | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_paneer_biryani.jpg` | [Paneer Biriyani.jpg](https://commons.wikimedia.org/wiki/File:Paneer_Biriyani.jpg) | Yakshitha | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_paneer_tikka_salad.jpg` | [Paneer_tikka.jpg](https://commons.wikimedia.org/wiki/File:Paneer_tikka.jpg) | Meghana Mohanty | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_pani_puri.jpg` | [Pani_Puri1.JPG](https://commons.wikimedia.org/wiki/File:Pani_Puri1.JPG) | Sruthi612 | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_peanut_chikki.jpg` | [Peanut_Chikki.JPG](https://commons.wikimedia.org/wiki/File:Peanut_Chikki.JPG) | Zeel Patel | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_prawn_curry.jpg` | [Prawn_curry_2021.jpg](https://commons.wikimedia.org/wiki/File:Prawn_curry_2021.jpg) | Vis M | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_quinoa_salad.jpg` | [BuddhaBowlLot.jpg](https://commons.wikimedia.org/wiki/File:BuddhaBowlLot.jpg) | PizzaMan | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_rasmalai.jpg` | [Ras_Malai_2.JPG](https://commons.wikimedia.org/wiki/File:Ras_Malai_2.JPG) | Shaharbano | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_rava_upma.jpg` | [A_photo_of_Upma.jpg](https://commons.wikimedia.org/wiki/File:A_photo_of_Upma.jpg) | Thamizhpparithi Maari | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_rogan_josh.jpg` | [Mutton_rogan_Josh_(kashmiri_cuisine).jpg](https://commons.wikimedia.org/wiki/File:Mutton_rogan_Josh_(kashmiri_cuisine).jpg) | Rajatsingh8808 | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_schezwan_fried_rice.jpg` | [Schezwan_fried_rice.jpg](https://commons.wikimedia.org/wiki/File:Schezwan_fried_rice.jpg) | Thamizhpparithi Maari | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_vada_pav.jpg` | [Vada_Pav-Indian_street_food.JPG](https://commons.wikimedia.org/wiki/File:Vada_Pav-Indian_street_food.JPG) | Rutvi Mistry | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_vada_pav_2.jpg` | [VadaPaav.JPG](https://commons.wikimedia.org/wiki/File:VadaPaav.JPG) | Planetvyom | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_vada_pav_3.jpg` | [Mumbai Vada Pav.jpg](https://commons.wikimedia.org/wiki/File:Mumbai_Vada_Pav.jpg) | Ask27 | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_vada_pav_4.jpg` | [Vada pav with garlic.jpg](https://commons.wikimedia.org/wiki/File:Vada_pav_with_garlic.jpg) | Shreya13jain | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_vada_pav_5.jpg` | [Indian Burger Vada Pav.jpg](https://commons.wikimedia.org/wiki/File:Indian_Burger_Vada_Pav.jpg) | Olivesil | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_veg_burger.jpg` | [Vegetarian Burger with Fries.jpg](https://commons.wikimedia.org/wiki/File:Vegetarian_Burger_with_Fries.jpg) | Mokshjuneja | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_veg_burger_2.jpg` | [Budapest, Istvánffi Veggie Burger, Duplaluxe burger.jpg](https://commons.wikimedia.org/wiki/File:Budapest,_Istv%C3%A1nffi_Veggie_Burger,_Duplaluxe_burger.jpg) | Christo | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_veg_burger_3.jpg` | [Beyond Meat.jpg](https://commons.wikimedia.org/wiki/File:Beyond_Meat.jpg) | Ofer Kor | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_veg_hakka_noodles.jpg` | [Homemade_Chow_mein_with_shrimps_and_meat_with_a_choy_and_Choung.jpg](https://commons.wikimedia.org/wiki/File:Homemade_Chow_mein_with_shrimps_and_meat_with_a_choy_and_Choung.jpg) | Peachyeung316 | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `dish_veg_manchurian.jpg` | [Veg_Manchurian.jpg](https://commons.wikimedia.org/wiki/File:Veg_Manchurian.jpg) | Sannidhishetty | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `restaurant_biryani.jpg` | ["Hyderabadi_Dum_Biryani".jpg](https://commons.wikimedia.org/wiki/File:%22Hyderabadi_Dum_Biryani%22.jpg) | Mahi Tatavarty | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `restaurant_chinese.jpg` | [Homemade_Chow_mein_with_shrimps_and_meat_with_a_choy_and_Choung.jpg](https://commons.wikimedia.org/wiki/File:Homemade_Chow_mein_with_shrimps_and_meat_with_a_choy_and_Choung.jpg) | Peachyeung316 | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `restaurant_desserts.jpg` | [Gulab-jamun-wallpaper-1.jpg](https://commons.wikimedia.org/wiki/File:Gulab-jamun-wallpaper-1.jpg) | Sapra5379 | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `restaurant_healthy.jpg` | [BuddhaBowlLot.jpg](https://commons.wikimedia.org/wiki/File:BuddhaBowlLot.jpg) | PizzaMan | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `restaurant_north_indian.jpg` | [Butter_Chicken_&_Butter_Naan_-_Home_-_Chandigarh_-_India_-_0006.jpg](https://commons.wikimedia.org/wiki/File:Butter_Chicken_%26_Butter_Naan_-_Home_-_Chandigarh_-_India_-_0006.jpg) | Yuvraj Singh 97 | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `restaurant_seafood.jpg` | [Ilish_fish_curry_in_Bangladesh_.jpg](https://commons.wikimedia.org/wiki/File:Ilish_fish_curry_in_Bangladesh_.jpg) | Ferdous | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `restaurant_south_indian.jpg` | [Masala_Dosa_2023.jpg](https://commons.wikimedia.org/wiki/File:Masala_Dosa_2023.jpg) | Yakshitha | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `restaurant_street_food.jpg` | [Pani_Puri1.JPG](https://commons.wikimedia.org/wiki/File:Pani_Puri1.JPG) | Sruthi612 | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |

`placeholder.svg` is original artwork created for this project and is released under the
same license as the repository. It is used only as a fallback if a local photo fails to load.
